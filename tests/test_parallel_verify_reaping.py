"""Exercise the production phase loop with real Linux child adoption."""

import ctypes
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from tests.test_parallel_verify import engine


ADAPTER = """import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

request = json.load(sys.stdin)
mode = request["mode"]
if mode in ("exited", "live"):
    # The launcher is a group leader. Only its forked child survives the
    # launcher, and it is adopted by the DevCore coordinator.
    program = '''
import os
import time
if os.fork() == 0:
    os.close(1)
    os.close(2)
    time.sleep(float(__import__("sys").argv[1]))
    os._exit(0)
os._exit(0)
'''
    launcher = subprocess.Popen([sys.executable, "-c", program, "0" if mode == "exited" else "30"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
    assert launcher.wait() == 0
    Path(request["marker"]).write_text(str(launcher.pid))
    if mode == "exited":
        deadline = time.monotonic() + 2
        while True:
            try:
                os.killpg(launcher.pid, 0)
            except ProcessLookupError:
                break
            if time.monotonic() >= deadline:
                sys.exit(51)
            time.sleep(.02)
    elif request.get("hold"):
        time.sleep(30)
if mode == "fail":
    sys.exit(23)
print(json.dumps({"protocol": 1, "mode": mode}))
"""


@unittest.skipUnless(sys.platform == "linux", "requires Linux subreaping")
class NativePhaseReapingTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.api = engine()
        self.generation = "native-reaping-test"
        self.libc = ctypes.CDLL(None)
        previous = ctypes.c_int()
        self.assertEqual(self.libc.prctl(37, ctypes.byref(previous), 0, 0, 0), 0)
        self.assertEqual(self.libc.prctl(36, 1, 0, 0, 0), 0)
        self.addCleanup(self.libc.prctl, 36, previous.value, 0, 0, 0)
        self.addCleanup(self.clean_adoptees)
        shim = self.root / "mise"
        shim.write_text("#!/bin/sh\nshift 2\nexec " + sys.executable + ' "$@"\n')
        shim.chmod(0o700)
        (self.root / "adapter").write_text(ADAPTER)

    def clean_adoptees(self):
        self.assertTrue(self.api["drain"](self.generation, include_adopted=True))

    def spec(self, mode, hold=False):
        env = dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}",
                   DEVCORE_VERIFY_GENERATION=self.generation)
        request = dict(mode=mode, marker=str(self.root / f"{mode}.pid"), hold=hold)
        return ("shard", self.root, "adapter", request, env, self.root / mode)

    def run_phases(self, modes, observe=lambda: None):
        return self.api["run_phase"]([self.spec(mode) for mode in modes], observe)

    def test_adopted_child_group_disappears_before_adapter_finishes(self):
        results = self.run_phases(["exited", "direct"])
        self.assertEqual([row["mode"] for row in results], ["exited", "direct"])
        group = int((self.root / "exited.pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.killpg(group, 0)

    def test_multiple_direct_workers_keep_the_actual_failure_status(self):
        with self.assertRaisesRegex(ValueError, r"shard adapter exited 23; see fail"):
            self.run_phases(["direct", "fail"])

    def test_live_adoptee_remains_visible_for_cleanup(self):
        self.assertEqual(self.run_phases(["live"])[0]["mode"], "live")
        group = int((self.root / "live.pid").read_text())
        self.assertTrue(list(self.api["adopted_processes"]()))
        os.killpg(group, 0)
        self.clean_adoptees()
        with self.assertRaises(ProcessLookupError):
            os.killpg(group, 0)

    def test_cancellation_stops_direct_worker_and_drains_live_adoptee(self):
        deadline = time.monotonic() + 3

        def cancel_after_adoption():
            if (self.root / "live.pid").exists():
                self.api["CANCELLED"] = True
            elif time.monotonic() >= deadline:
                self.fail("fixture did not start")

        with self.assertRaises(KeyboardInterrupt):
            self.api["run_phase"]([self.spec("live", hold=True)], cancel_after_adoption)
        group = int((self.root / "live.pid").read_text())
        self.clean_adoptees()
        with self.assertRaises(ProcessLookupError):
            os.killpg(group, 0)
