"""Opt-in synthetic campaign runner proof on a disposable isolated allocation."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from test_campaign import engine

IMAGE = "sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873"


from test_campaign_provision_integration import docker_reports_absent


@unittest.skipUnless(os.environ.get("DEVCORE_CAMPAIGN_RUN_PROOF") == "1", "synthetic runner proof requires explicit opt-in")
class CampaignRunnerProof(unittest.TestCase):
    def test_run_with_exact_cleanup(self):
        api = engine()
        # Refuse a busy endpoint before making any resources or secret files.
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 55438))
            except OSError:
                self.skipTest("synthetic port 55438 unavailable")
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

            # This cooperating child has no provider or application integration. It
            # uses only the private campaign password file supplied by the runner.
            child_code = """import os, subprocess
password = open(os.environ['DEVCORE_CAMPAIGN_PASSWORD_FILE']).read().strip()
env = {'PATH': os.environ['PATH'], 'PGPASSWORD': password, 'PGCONNECT_TIMEOUT': '5'}
p = subprocess.run(['psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-p', '55438', '-U', 'new_you_campaign_app', '-d', 'new_you_campaign'], input='CREATE TABLE public.synthetic_run (value integer); INSERT INTO public.synthetic_run VALUES (42); SELECT value FROM public.synthetic_run;', text=True, capture_output=True, env=env, timeout=15)
assert p.returncode == 0 and p.stdout.strip().endswith('42')
"""
            child_code = '; '.join(child_code.splitlines())
            intent = {'version': 1, 'action': 'run', 'manifest_sha256': row['manifest_sha256'],
                      'allocation_id': allocation, 'generation': generation,
                      'argv': [sys.executable, '-c', child_code], 'expires_at': now + 600}
            intent_path = state / 'run-intent.json'
            api['save'](intent_path, intent)
            with (patch.object(api['pwd'], 'getpwuid', return_value=SimpleNamespace(pw_dir=str(root))),
                  patch.dict(api, {'campaign_owner_approval': lambda *_: None,
                                   'campaign_run_owner_approval': lambda *_: {'author': 'JCSchoeman96', 'url': 'synthetic-run'},
                                   'campaign_verify_sources': lambda *_: None,
                                   'campaign_verify_binding': lambda *_: None})):
                result = api['campaign_run'](state, registry, intent_path, 'synthetic-run')
            self.assertEqual(result, {'state': 'retained', 'exit_code': 0})
            self.assertEqual(api['campaign_private_read'](registry)['state'], 'retained')
            env = {'PATH': os.environ['PATH'], 'PGPASSWORD': Path(manifest['app_file']).read_text().strip(),
                   'PGCONNECT_TIMEOUT': '5'}
            result = subprocess.run(['psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-p', '55438',
                                     '-U', manifest['runtime_role'], '-d', manifest['database'], '-c',
                                     'SELECT value FROM public.synthetic_run'], env=env, text=True,
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), '42')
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
