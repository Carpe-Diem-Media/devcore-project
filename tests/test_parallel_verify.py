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
        info = {"Id": identity, "Config": {"Labels": {api["LABEL"]: generation}}}
        with (TemporaryDirectory() as root,
              patch.dict(api, {"command": docker, "container_info": lambda *args: info}),
              self.assertRaisesRegex(ValueError, "docker startup failed")):
            try:
                api["create_database"](row, allocation, settings, Path(root), {}, lambda: None)
            finally:
                recorded = api["read"](Path(root) / "state.json")
                self.assertEqual(recorded["allocations"][0]["id"], identity)
                self.assertEqual(docker.call_count, 2)
