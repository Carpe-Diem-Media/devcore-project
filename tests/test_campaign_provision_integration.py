"""Opt-in synthetic test of campaign_provision against an isolated allocation."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from test_campaign import engine

IMAGE = "sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873"


def docker_reports_absent(result, kind, identifier):
    if kind == "container":
        expected = f"Error response from daemon: No such container: {identifier}"
    elif kind == "volume":
        expected = f"Error response from daemon: get {identifier}: no such volume"
    else:
        return False
    return result.returncode != 0 and result.stderr.strip() == expected


class DockerAbsenceTests(unittest.TestCase):
    def test_requires_exact_docker_absence_for_expected_target(self):
        result = SimpleNamespace(returncode=1, stderr="Error response from daemon: No such container: abc\n")
        self.assertTrue(docker_reports_absent(result, "container", "abc"))
        self.assertFalse(docker_reports_absent(result, "container", "other"))
        self.assertFalse(docker_reports_absent(result, "volume", "abc"))
        self.assertFalse(docker_reports_absent(SimpleNamespace(returncode=1, stderr="daemon unavailable"), "container", "abc"))
        self.assertFalse(docker_reports_absent(SimpleNamespace(returncode=0, stderr=result.stderr), "container", "abc"))
        volume = SimpleNamespace(returncode=1, stderr="Error response from daemon: get abc: no such volume\n")
        self.assertTrue(docker_reports_absent(volume, "volume", "abc"))
        self.assertFalse(docker_reports_absent(volume, "volume", "other"))


@unittest.skipUnless(os.environ.get("DEVCORE_CAMPAIGN_PROVISION_PROOF") == "1", "synthetic provisioning requires explicit opt-in")
class CampaignProvisionProof(unittest.TestCase):
    def test_provision_and_persistent_database_with_exact_cleanup(self):
        api = engine()
        # Refuse a busy endpoint before making any resources or secret files.
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 55438))
        root = Path(tempfile.mkdtemp(prefix="devcore-campaign-provision-proof-"))
        root.chmod(0o700)
        state = root / ".local/state/devcore-verification-v1"
        state.mkdir(parents=True, mode=0o700)
        allocation, generation = uuid.uuid4().hex, uuid.uuid4().hex
        secret_dir = state / ("campaign-secrets-" + allocation)
        now = int(time.time())
        manifest = {"version": 1, "allocation_id": allocation, "generation": generation,
                    "issued_at": now - 1, "expires_at": now + 1800,
                    "devcore_source": "a" * 40, "project_source": "b" * 40,
                    "project_tree": "c" * 40, "executable_sha256": "d" * 64,
                    "devcore_root": str(root), "project_root": str(root), "image_id": IMAGE,
                    "container_name": "devcore-campaign-" + generation,
                    "volume_name": "devcore-campaign-" + allocation, "port": 55438,
                    "admin_file": str(secret_dir / "admin-password"), "app_file": str(secret_dir / "app-password"),
                    "expected_owner": "devcore_campaign_admin", "database": "new_you_campaign",
                    "runtime_role": "new_you_campaign_app", "marker": "newyou-campaign:" + allocation}
        registry = state / "campaign-registry.json"
        row = {"version": 1, "state": "authorized", "manifest": manifest,
               "manifest_sha256": api["campaign_manifest_digest"](manifest),
               "approval": {"author": "JCSchoeman96", "url": "synthetic-test"}}
        api["save"](registry, row)
        clean = False
        completed = False

        def docker(*args):
            return subprocess.run(["docker", "--host", "unix:///var/run/docker.sock", *args],
                                  capture_output=True, text=True, timeout=30)

        try:
            # Only external source and owner validation are substituted; the real
            # proposal, Docker preflight, provisioning, PostgreSQL and verifier run.
            with (patch.object(api["pwd"], "getpwuid", return_value=SimpleNamespace(pw_dir=str(root))),
                  patch.dict(api, {"campaign_owner_approval": lambda *_: None,
                                   "campaign_verify_sources": lambda *_: None})):
                result = api["campaign_provision"](state, registry)
            self.assertEqual(result["state"], "ready")
            row = api["campaign_private_read"](registry)
            identifier = row["container_id"]
            self.assertRegex(identifier, r"^[0-9a-f]{64}$")

            def app_sql(sql):
                env = {"PATH": os.environ["PATH"], "PGPASSWORD": Path(manifest["app_file"]).read_text().strip(),
                       "PGCONNECT_TIMEOUT": "5"}
                return subprocess.run(["psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-p", "55438",
                                       "-U", manifest["runtime_role"], "-d", manifest["database"]],
                                      input=sql, env=env, text=True, capture_output=True, timeout=15)

            created = app_sql("CREATE TABLE public.synthetic_persistence (value integer); INSERT INTO public.synthetic_persistence VALUES (42);\n")
            self.assertEqual(created.returncode, 0, "application DDL failed")
            stopped = docker("restart", identifier)
            self.assertEqual(stopped.returncode, 0, "synthetic container restart failed")
            for _ in range(60):
                check = app_sql("SELECT value FROM public.synthetic_persistence;\n")
                if check.returncode == 0:
                    break
                time.sleep(.25)
            self.assertEqual(check.returncode, 0, "database unavailable after restart")
            self.assertEqual(check.stdout.strip(), "42")
            for sql in ("CREATE DATABASE forbidden;", "CREATE ROLE forbidden;"):
                denied = app_sql(sql)
                self.assertNotEqual(denied.returncode, 0)
                self.assertIn("permission denied", denied.stderr.lower())
            completed = True
        finally:
            # Any incomplete or uncertain request retains its registry, secrets and
            # resources for inspection. No guessed names are used for deletion.
            if completed:
                row = api["campaign_private_read"](registry)
                identifier = row.get("container_id")
                ci = docker("container", "inspect", identifier)
                vi = docker("volume", "inspect", manifest["volume_name"])
                try:
                    container, volume = json.loads(ci.stdout)[0], json.loads(vi.stdout)[0]
                    if ci.returncode != 0 or vi.returncode != 0:
                        raise ValueError("inspection unavailable")
                    api["campaign_verify_ownership"](container, volume, {**manifest, "container_id": identifier,
                                                                          "creation_nonce": row["creation_nonce"]})
                    removed = docker("rm", "-f", identifier)
                    absent = docker("container", "inspect", identifier)
                    if removed.returncode != 0 or not docker_reports_absent(absent, "container", identifier):
                        raise ValueError("container removal uncertain")
                    # Re-inspect the exact volume and nonce after container removal.
                    current = docker("volume", "inspect", manifest["volume_name"])
                    volume_now = json.loads(current.stdout)[0]
                    if current.returncode != 0 or volume_now != volume:
                        raise ValueError("volume identity changed")
                    removed_volume = docker("volume", "rm", manifest["volume_name"])
                    absent_volume = docker("volume", "inspect", manifest["volume_name"])
                    clean = (removed_volume.returncode == 0 and docker_reports_absent(absent_volume, "volume", manifest["volume_name"]))
                except (ValueError, KeyError, TypeError, IndexError):
                    clean = False
            if clean:
                shutil.rmtree(root)
            else:
                print(f"Synthetic provisioning quarantined; preserve evidence at {registry}")
        self.assertTrue(clean, "synthetic cleanup could not be verified")
