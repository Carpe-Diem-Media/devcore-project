from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "bin/devcore-project"


def engine():
    code = SOURCE.read_text().split("# DEVCORE_VERIFY_PYTHON_BEGIN\n")[1]
    code = code.split("\n# DEVCORE_VERIFY_PYTHON_END")[0]
    namespace = {"__name__": "verify_test"}
    exec(compile(code, str(SOURCE), "exec"), namespace)
    return namespace


class VerificationEngineTests(unittest.TestCase):
    def test_lpt_is_deterministic_and_balances_slow_files(self):
        self.assertEqual(engine()["allocate"]({"a": 7, "b": 6, "c": 5, "d": 4}, 2),
                         [["a", "d"], ["b", "c"]])

    def test_admission_respects_port_capacity_and_worker_limit(self):
        workers = engine()["worker_count"]
        self.assertEqual(workers(4, 4, 4, 4), 4)
        self.assertEqual(workers(4, 3, 4, 4), 2)
        self.assertEqual(workers(4, 4, 1, 4), 1)
        self.assertEqual(workers(2, 0, 4, 4), 0)
        self.assertEqual(workers(2, 4, 4, 1), 1)

    def test_cache_excludes_links_outside_private_copy_and_detects_changes(self):
        manifest = engine()["cache_manifest"]
        with TemporaryDirectory() as root:
            root = Path(root)
            deps = root / "deps"
            deps.mkdir()
            payload = deps / "payload"
            payload.write_text("old")
            original = manifest(root, ["deps"])
            payload.write_text("new")
            self.assertNotEqual(manifest(root, ["deps"]), original)
            (deps / "escape").symlink_to("/etc/passwd")
            with self.assertRaisesRegex(ValueError, "unsafe"):
                manifest(root, ["deps"])


class ProtocolTests(unittest.TestCase):
    def test_rejects_protocol_mismatch_and_outside_cache_paths(self):
        parse = engine()["adapter_description"]
        good = {"protocol": 1, "cache_inputs": ["mix.lock"], "cache_paths": ["deps", "_build"],
                "database": "verify_test", "role": "verify_test", "marker": "verify-disposable"}
        self.assertEqual(parse(good), good)
        for key, value in (("protocol", 2), ("protocol", True), ("cache_paths", ["../deps"]),
                           ("role", "postgres"), ("marker", "x';")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                parse({**good, key: value})

    def test_shard_rejects_stale_missing_and_wrong_allocation(self):
        verify = engine()["verify_shard"]
        source = {"head": "h", "tree": "t"}
        good = {"generation": "g", "source": source, "shard": 1, "allocation": "a",
                "units": ["test/a.exs"], "status": "executed"}
        verify(good, "g", source, 1, "a", ["test/a.exs"])
        for key, value in (("generation", "old"), ("allocation", None), ("units", []),
                           ("units", ["test/a.exs", "test/a.exs"]), ("source", {"head": "stale"})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify({**good, key: value}, "g", source, 1, "a", ["test/a.exs"])

    def test_timing_reuses_only_compatible_validated_units(self):
        api = engine()
        with TemporaryDirectory() as root:
            history = Path(root) / "timing.json"
            api["publish_history"](history, {"a": "x", "b": "y"}, {"a": 9, "b": 4})
            weights, rows = api["weights_and_history"](history, {"a": "x", "b": "changed"})
            self.assertEqual(weights, {"a": 9, "b": 5_000_000})
            self.assertEqual(set(rows), {"a"})
            with self.assertRaises(ValueError):
                api["publish_history"](history, {"a": "x", "b": "y"}, {"a": 0})

    def test_duplicate_adapter_json_keys_fail_closed(self):
        with TemporaryDirectory() as root:
            response = Path(root) / "response.json"
            response.write_text('{"units":{"a":"older", "a":"newer"}}')
            with self.assertRaisesRegex(ValueError, "duplicate JSON field"):
                engine()["read"](response)

    def test_timing_publication_merges_concurrent_compatible_observations(self):
        from concurrent.futures import ThreadPoolExecutor

        api = engine()
        with TemporaryDirectory() as root, ThreadPoolExecutor(2) as writers:
            path = Path(root) / "timing.json"
            updates = [writers.submit(api["publish_history"], path, {"a": "same"}, {"a": value})
                       for value in (5, 13)]
            for update in updates:
                update.result()
            self.assertEqual(sorted(api["read"](path)["a"]["samples"]), [5, 13])

    def test_recovery_never_removes_a_foreign_container_on_the_registered_name(self):
        from unittest.mock import patch

        api = engine()
        row = {"generation": "owned", "owner": ["past-boot", 1, "1"],
               "allocations": [{"name": "exact", "id": "expected"}]}
        foreign = {"Id": "expected", "Config": {"Labels": {api["LABEL"]: "foreign"}}}
        with (patch.dict(api, {"container_info": lambda *_: foreign}),
              self.assertRaisesRegex(ValueError, "different ownership")):
            api["cleanup"](row, Path("/not-used"))

    def test_headroom_accounts_for_memory_cpu_background_load_and_disk(self):
        api = engine()
        gib = api["GIB"]
        baseline = {"available": 12 * gib, "cpus": 12, "load": 3, "disk_free": 8 * gib}
        self.assertEqual(api["headroom"](baseline), 4)
        self.assertEqual(api["headroom"]({**baseline, "available": 7 * gib}), 2)
        self.assertEqual(api["headroom"]({**baseline, "load": 11}), 0)
        self.assertEqual(api["headroom"]({**baseline, "disk_free": gib}), 0)

    def test_failed_docker_start_preserves_the_exact_precreated_allocation(self):
        from unittest.mock import Mock, patch

        api = engine()
        generation = "a" * 32
        identity = "b" * 64
        allocation = {"port": 55434, "name": "fixture", "identity": "c" * 32, "id": None}
        row = {"generation": generation, "allocations": [allocation]}
        settings = {"marker": "fixture", "role": "fixture_test", "database": "fixture_test"}
        docker = Mock(side_effect=[identity, ValueError("docker startup failed")])
        info = {"Id": identity, "Config": {"Labels": {api["LABEL"]: generation, api["ALLOCATION_LABEL"]: allocation["identity"]}}}
        with (TemporaryDirectory() as root,
              patch.dict(api, {"command": docker, "container_info": lambda *args: info}),
              self.assertRaisesRegex(ValueError, "docker startup failed")):
            try:
                api["create_database"](row, allocation, settings, Path(root), {}, lambda: None)
            finally:
                recorded = api["read"](Path(root) / "state.json")
                self.assertEqual(recorded["allocations"][0]["id"], identity)
                self.assertEqual(docker.call_count, 2)

    def test_uncertain_creation_stays_charged_until_the_late_container_is_removed(self):
        from unittest.mock import Mock, patch

        api = engine()
        generation, identity, identifier = "a" * 32, "b" * 32, "c" * 64
        allocation = {"name": "expected", "id": None, "identity": identity, "creation": "uncertain"}
        row = {"generation": generation, "owner": ["past-boot", 1, "1"], "allocations": [allocation]}
        late = {"Id": identifier, "Name": "/renamed", "Config": {"Labels": {
            api["LABEL"]: generation, "io.devcore.verify.allocation": identity}}}
        with TemporaryDirectory() as directory:
            run = Path(directory)
            remove = Mock()
            with patch.dict(api, {"container_info": Mock(return_value=None),
                                  "owned_containers": Mock(return_value=[]), "command": remove}):
                self.assertFalse(api["cleanup"](row, run))
                remove.assert_not_called()
            with patch.dict(api, {"owned_containers": Mock(side_effect=[[late], []]), "container_info": Mock(return_value=None),
                                  "command": remove}):
                self.assertTrue(api["cleanup"](row, run))
                self.assertEqual(allocation["id"], identifier)
                self.assertIn(identifier, remove.call_args.args[0])

    def test_resource_checkpoint_interrupts_a_long_command(self):
        from unittest.mock import patch
        import sys
        import time

        api = engine()

        launched = []
        popen = api["subprocess"].Popen
        with TemporaryDirectory() as directory:
            marker = Path(directory) / "running"

            def start(*args, **kwargs):
                process = popen(*args, **kwargs)
                launched.append(process)
                return process

            def trip():
                if marker.exists():
                    self.assertIsNone(launched[0].poll())
                    raise api["ExecutionLimit"]("workstation memory or swap threshold exceeded")

            script = "import pathlib, sys, time; pathlib.Path(sys.argv[1]).touch(); time.sleep(10)"
            started = time.monotonic()
            with (patch.dict(api, {"EXECUTION_CHECK": trip}),
                  patch.object(api["subprocess"], "Popen", start),
                  self.assertRaisesRegex(api["ExecutionLimit"], "swap threshold")):
                api["command"]((sys.executable, "-c", script, str(marker)), timeout=5)
            self.assertLess(time.monotonic() - started, 3)
            self.assertEqual(len(launched), 1)
            self.assertIsNotNone(launched[0].poll())


    def test_known_container_is_removed_by_id_even_when_renamed(self):
        from unittest.mock import Mock, patch

        api = engine()
        identifier = "c" * 64
        allocation = {"name": "reserved-name", "id": identifier, "identity": "owned", "creation": "verified"}
        row = {"generation": "generation", "owner": ["past-boot", 1, "1"], "allocations": [allocation]}
        owned = {"Id": identifier, "Name": "/renamed", "Config": {"Labels": {
            api["LABEL"]: "generation", api["ALLOCATION_LABEL"]: "owned"}}}
        exact_lookup = Mock(side_effect=[owned, None])
        remove = Mock()
        with (TemporaryDirectory() as run,
              patch.dict(api, {"container_info": exact_lookup, "owned_containers": Mock(return_value=[]),
                               "command": remove})):
            self.assertTrue(api["cleanup"](row, Path(run)))
        self.assertEqual([call.args[0] for call in exact_lookup.call_args_list], [identifier, identifier])
        self.assertEqual(remove.call_args.args[0][-1], identifier)

    def test_final_pressure_failure_rolls_back_timing_publication(self):
        from unittest.mock import Mock

        api = engine()
        with TemporaryDirectory() as root:
            history = Path(root) / "timing.json"
            api["publish_history"](history, {"a": "blob"}, {"a": 5})
            original = history.read_bytes()
            validate = Mock(side_effect=[None, api["ExecutionLimit"]("swap threshold")])
            with self.assertRaisesRegex(api["ExecutionLimit"], "swap threshold"):
                api["publish_history"](history, {"a": "blob"}, {"a": 20}, validate)
            self.assertEqual(history.read_bytes(), original)

    def test_final_guard_forces_a_fresh_swap_measurement(self):
        from unittest.mock import Mock, patch

        api = engine()
        initial = {"available": 4 * api["GIB"], "swap_out": 0}
        tripped = {**initial, "swap_out": api["GIB"]}
        samples = Mock(side_effect=[initial, initial.copy(), tripped])
        with patch.dict(api, {"sample": samples, "tagged_processes": lambda _: []}):
            observe, evidence = api["execution_guard"](Path("."), "generation", 60)
            observe()
            observe()  # Normal monitoring is rate-limited.
            with self.assertRaisesRegex(api["ExecutionLimit"], "swap threshold"):
                observe(force=True)
            self.assertEqual(evidence["samples"][-1]["swap_out"], api["GIB"])

    def test_create_timeout_is_recorded_before_the_client_is_started(self):
        import subprocess
        from unittest.mock import patch

        api = engine()
        allocation = {"name": "expected", "port": 55434, "id": None, "identity": "a" * 32,
                      "creation": "not-submitted"}
        row = {"generation": "b" * 32, "allocations": [allocation]}
        settings = {"marker": "test", "role": "fixture_test", "database": "fixture_test"}
        with TemporaryDirectory() as directory:
            run = Path(directory)

            def timeout(*args, **kwargs):
                recorded = api["read"](run / "state.json")["allocations"][0]
                self.assertEqual(recorded["creation"], "uncertain")
                self.assertIsNone(recorded["id"])
                raise subprocess.TimeoutExpired("docker", 20)

            with (patch.dict(api, {"command": timeout}),
                  self.assertRaises(subprocess.TimeoutExpired)):
                api["create_database"](row, allocation, settings, run, {}, lambda: None)
            self.assertEqual(allocation["creation"], "uncertain")

    def test_pressure_after_application_verification_cannot_report_success(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        api = engine()
        root = Path.cwd()
        source = {"head": "head", "tree": "tree"}
        passed = {"available": 4 * api["GIB"], "swap_out": 0}
        pressure = {**passed, "swap_out": api["GIB"]}
        with TemporaryDirectory() as home:
            history = Path(home) / "timing.json"
            publish = Mock()
            cleanup = Mock(return_value=True)
            with (patch.dict(api, {
                "candidate": Mock(return_value=source), "command": Mock(side_effect=[str(root), "100755 blob "]),
                "admit": Mock(), "execute": Mock(return_value=(history, {"a": "blob"}, {"a": 5})),
                "sample": Mock(side_effect=[passed, pressure]), "publish_history": publish,
                "cleanup": cleanup, "tagged_processes": lambda _: [],
            }), patch.object(api["pwd"], "getpwuid", return_value=SimpleNamespace(pw_dir=home)),
                patch.object(api["signal"], "signal"), redirect_stderr(StringIO()), redirect_stdout(StringIO())):
                self.assertEqual(api["main"](["--adapter", "adapter"]), 1)
            row = api["read"](next(Path(home).glob(".local/state/*/run-*/state.json")))
            self.assertEqual((row["state"], row["cleanup"]), ("failed", "clean"))
            self.assertIn("swap threshold", row["failure"])
            cleanup.assert_called_once()
            publish.assert_not_called()

    def test_proven_non_submission_releases_capacity(self):
        from unittest.mock import Mock, patch

        for failure in ("guard", "launch"):
            with self.subTest(failure=failure), TemporaryDirectory() as directory:
                api = engine()
                run = Path(directory)
                allocation = {"name": "expected", "port": 55434, "id": None, "identity": "a" * 32,
                              "creation": "not-submitted"}
                row = {"generation": "b" * 32, "owner": ["past-boot", 1, "1"],
                       "allocations": [allocation]}
                settings = {"marker": "test", "role": "fixture_test", "database": "fixture_test"}
                gate = Mock(side_effect=[None, api["ExecutionLimit"]("pressure")]) if failure == "guard" else Mock()
                launch = Mock(side_effect=FileNotFoundError("docker"))
                with (patch.dict(api, {"EXECUTION_CHECK": gate}),
                      patch.object(api["subprocess"], "Popen", launch),
                      self.assertRaises(api["ExecutionLimit"] if failure == "guard" else FileNotFoundError)):
                    api["create_database"](row, allocation, settings, run, {}, lambda: None)
                self.assertEqual(launch.call_count, int(failure == "launch"))
                self.assertEqual(api["read"](run / "state.json")["allocations"][0]["creation"], "not-submitted")
                self.assertTrue(api["cleanup"](row, run))

    def test_final_validation_io_error_restores_timing_history(self):
        from unittest.mock import Mock

        api = engine()
        with TemporaryDirectory() as directory:
            history = Path(directory) / "timing.json"
            api["publish_history"](history, {"a": "blob"}, {"a": 5})
            previous = history.read_bytes()
            with self.assertRaisesRegex(OSError, "sampling unavailable"):
                api["publish_history"](history, {"a": "blob"}, {"a": 20},
                                       Mock(side_effect=[None, OSError("sampling unavailable")]))
            self.assertEqual(history.read_bytes(), previous)

    def test_operator_confirmation_requires_abandoned_empty_allocation_then_releases_it(self):
        from unittest.mock import Mock, patch

        api = engine()
        generation = "a" * 32
        target = f"{generation}:55434"
        allocation = {"name": f"dc-verify-{generation}-55434", "port": 55434, "id": None,
                      "identity": "b" * 32, "creation": "uncertain"}
        row = {"generation": generation, "owner": ["past-boot", 1, "1"], "allocations": [allocation],
               "cleanup": "quarantined", "state": "incomplete"}
        inventory = Mock(return_value=[])
        with (TemporaryDirectory() as directory,
              patch.dict(api, {"owned_containers": Mock(return_value=[]), "docker_inventory": inventory,
                               "tagged_processes": lambda _: [], "available_ports": lambda _: [55434]})):
            state = Path(directory)
            run = api["private"](state / f"run-{generation}")
            api["save"](run / "state.json", row)
            self.assertEqual(len(api["reconcile"](state, None)[0]["allocations"]), 1)
            inventory.return_value = [{"Id": "foreign"}]
            with self.assertRaisesRegex(ValueError, "still shows"):
                api["confirm_drained_absent"](state, target)
            self.assertEqual(api["read_run"](run)["allocations"][0]["creation"], "uncertain")
            inventory.return_value = []
            api["confirm_drained_absent"](state, target)
            self.assertEqual(api["reconcile"](state, None), [])
            self.assertEqual(api["read_run"](run)["cleanup"], "clean")
            self.assertEqual(api["worker_count"](1, 1, 4, 4), 1)
