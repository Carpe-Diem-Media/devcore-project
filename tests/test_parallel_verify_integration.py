"""Opt-in native handoff fixture, using only execution-owned disposable PostgreSQL."""

import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import socket
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "bin/devcore-project"
STATE = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/state/devcore-verification-v1"
FIXTURES = REPO / "tests/fixtures"


@unittest.skipUnless(os.environ.get("DEVCORE_RUN_VERIFY_INTEGRATION") == "1",
                     "requires Linux, Docker postgres:18.6-alpine, Mise and pinned BEAM")
class ParallelVerificationIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.processes = []
        self.addCleanup(self.stop_all)

    def stop_all(self):
        for process in self.processes:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
            try:
                process.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
        subprocess.run([CLI, "verify", "--recover"], capture_output=True, timeout=35)

    def project(self, name):
        path = Path(self.temp.name) / name
        path.mkdir()
        shutil.copy(FIXTURES / "verify_adapter.py", path / "adapter")
        (path / "adapter").chmod(0o755)
        shutil.copy(FIXTURES / "verify_formatter.ex", path / "fixture_formatter.ex")
        (path / ".tool-versions").write_text("erlang 29.1.2\nelixir 1.20.5-otp-29\n")
        (path / ".gitignore").write_text("_build/\ntmp/\n")
        (path / "test").mkdir()
        for n in range(4):
            (path / f"test/unit{n}_test.exs").write_text(
                f'defmodule Unit{n} do\n  use ExUnit.Case\n'
                f'  test "unit {n}", do: assert(2 + 2 == 4)\nend\n')
        for argv in (["git", "init", "-q"], ["git", "add", "."],
                     ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                      "commit", "-qm", "Synthetic verification project"]):
            subprocess.run(argv, cwd=path, check=True)
        return path

    def launch(self, path, seed=17, workers=2, cold=False):
        argv = [CLI, "verify", "--adapter", "adapter", "--workers", str(workers),
                "--wait", "50", "--timeout", "120", "--seed", str(seed)]
        if cold:
            argv += ["--cold"]
        process = subprocess.Popen(argv, cwd=path, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.processes.append(process)
        return process

    def state(self, checkout, state):
        deadline = time.monotonic() + 80
        while time.monotonic() < deadline:
            for record in STATE.glob("run-*/state.json"):
                row = json.loads(record.read_text())
                if row["checkout"] == str(checkout) and row["state"] == state:
                    return record.parent, row
            time.sleep(0.1)
        self.fail(f"{checkout.name} did not enter {state}")

    def finish(self, process, code):
        output, error = process.communicate(timeout=150)
        self.assertEqual(process.returncode, code, (output, error))
        return Path((output or error).strip().split("Evidence: ")[-1])

    def test_concurrent_isolation_cancel_cache_and_failure(self):
        first = self.project("first")
        second = self.project("second")
        slow = self.launch(first, 92, workers=1, cold=True)
        cancelled_run, cancelled = self.state(first, "running")
        other = self.launch(second, workers=1)
        other_run = self.finish(other, 0)
        completed = json.loads((other_run / "state.json").read_text())
        self.assertEqual(completed["cleanup"], "clean")
        self.assertEqual(completed["cache"], "hit")
        ready = completed["allocations"][0]
        blocked = cancelled["allocations"][0]
        self.assertNotEqual(ready["port"], blocked["port"])
        self.assertNotEqual(ready["identity"], blocked["identity"])
        self.assertNotEqual(ready["id"], blocked["id"])
        self.assertEqual(slow.poll(), None)
        slow.send_signal(signal.SIGTERM)
        self.assertEqual(self.finish(slow, 130), cancelled_run)
        self.assertEqual(json.loads((cancelled_run / "state.json").read_text())["cleanup"], "clean")

        warm = self.finish(self.launch(first, workers=1), 0)
        warm_state = json.loads((warm / "state.json").read_text())
        self.assertEqual(warm_state["cache"], "hit")
        plan = json.loads((warm / "evidence/plan.json").read_text())
        self.assertTrue(all(0 < value < 5_000_000 for value in plan["weights_us"].values()))
        self.assertNotEqual(warm_state["allocations"][0]["identity"], blocked["identity"])
        log = (warm / "evidence/shard-1/diagnostic.log").read_text()
        self.assertIn("[redacted]", log)
        self.assertNotRegex(log, r"(?m)^[0-9a-f]{64}$")

        failed = self.finish(self.launch(first, seed=91, workers=1), 1)
        failure = json.loads((failed / "state.json").read_text())
        self.assertEqual(failure["state"], "failed")
        self.assertIn("exited 91", failure["failure"])
        self.assertEqual(failure["cleanup"], "clean")
        self.assertFalse((failed / "evidence/verify/output.json").exists())

    def test_coordinator_death_recovery_and_occupied_candidate_port(self):
        project = self.project("crash")
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 55434))
            occupied.listen()
            worker = self.launch(project, 92, workers=1)
            run, active = self.state(project, "running")
            self.assertNotEqual(active["allocations"][0]["port"], 55434)
            worker.kill()
            worker.communicate(timeout=10)
            allocation = active["allocations"][0]
            subprocess.run(["docker", "--host", "unix:///var/run/docker.sock", "rename",
                            allocation["id"], allocation["name"] + "-renamed"], check=True,
                           capture_output=True, timeout=10)
            recovered = subprocess.run([CLI, "verify", "--recover"], text=True, capture_output=True,
                                       timeout=35)
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            state = json.loads((run / "state.json").read_text())
            self.assertEqual((state["state"], state["cleanup"]), ("incomplete", "clean"))
            self.assertEqual(subprocess.run(["docker", "--host", "unix:///var/run/docker.sock",
                                             "inspect", allocation["id"]], capture_output=True,
                                            timeout=10).returncode, 1)
            self.assertEqual(occupied.getsockname()[1], 55434)
            self.finish(self.launch(project, workers=1), 0)

    @unittest.skipUnless(os.environ.get("DEVCORE_VERIFY_TEST_FOUR") == "1",
                         "requires four open ports and full workstation headroom")
    def test_four_worker_limit_queues_and_cancels_without_touching_owner(self):
        owner = self.project("four")
        waiter = self.project("queued")
        process = self.launch(owner, 92, workers=4)
        owner_run, active = self.state(owner, "running")
        self.assertEqual(len(active["allocations"]), 4)
        waiting = self.launch(waiter, workers=2)
        pending_run, pending = self.state(waiter, "waiting")
        self.assertEqual(pending["allocations"], [])
        waiting.send_signal(signal.SIGTERM)
        self.assertEqual(self.finish(waiting, 130), pending_run)
        self.assertIsNone(process.poll())
        process.send_signal(signal.SIGTERM)
        self.assertEqual(self.finish(process, 130), owner_run)
        completed = self.finish(self.launch(owner, workers=4), 0)
        state = json.loads((completed / "state.json").read_text())
        self.assertEqual(len(state["allocations"]), 4)
        self.assertEqual(state["cleanup"], "clean")
        self.assertEqual(len({item["identity"] for item in state["allocations"]}), 4)

    def test_two_workers_and_failed_preparation_retain_first_error(self):
        project = self.project("two")
        for seed, phase, cold in ((94, "prepare", True), (95, "gates", False), (93, "shard", False)):
            with self.subTest(phase=phase):
                run = self.finish(self.launch(project, seed, workers=2, cold=cold), 1)
                row = json.loads((run / "state.json").read_text())
                self.assertEqual((row["state"], row["cleanup"]), ("failed", "clean"))
                self.assertIn(phase, row["failure"])
                self.assertFalse((run / "evidence/verify/output.json").exists())
        run = self.finish(self.launch(project, workers=2), 0)
        row = json.loads((run / "state.json").read_text())
        self.assertEqual(len(row["allocations"]), 2)
        self.assertEqual(row["cleanup"], "clean")

    @unittest.skipUnless(os.environ.get("DEVCORE_VERIFY_NEWYOU_REPO"),
                         "needs the local Git objects for the exact NewYou pilot")
    def test_pinned_newyou_discovery_and_identity_contract(self):
        source = Path(os.environ["DEVCORE_VERIFY_NEWYOU_REPO"])
        pinned = "1fb44ad9a8f55d51e550280d367fc1a0eb65c9e2"
        project = self.project("newyou-contract")
        shutil.copyfile(FIXTURES / "newyou_verify_adapter.py", project / "adapter")
        for path in ("tools/exunit_ci.py", "tools/exunit_timing.py", "tools/ci/fixtures/exunit_events.exs",
                     "test/support/ci_exunit_formatter.ex"):
            target = project / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(subprocess.check_output(["git", "-C", source, "show", f"{pinned}:{path}"]))
        for test in (project / "test").glob("unit*.exs"):
            test.unlink()
        for index in range(4):
            (project / f"test/ci_exunit_case{index}_test.exs").write_text(
                f"# Test unit {index} is generated by the pinned NewYou ExUnit fixture.\n")
        with (project / ".gitignore").open("a") as output:
            output.write("__pycache__/\n")
        subprocess.run(["git", "add", "-A"], cwd=project, check=True)
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                        "commit", "-qm", "Pin NewYou ExUnit contract"], cwd=project, check=True)
        run = self.finish(self.launch(project, workers=2), 0)
        receipt = json.loads((run / "evidence/verify/output.json").read_text())
        self.assertEqual(receipt["tests"], 24)
        self.assertEqual(len(receipt["durations_us"]), 4)
