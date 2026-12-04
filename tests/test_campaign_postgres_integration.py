"""Opt-in synthetic privilege proof. Never connects to an existing PostgreSQL service."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid


IMAGE = "sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873"
LABEL = "io.devcore.campaign.synthetic-test"


@unittest.skipUnless(os.environ.get("DEVCORE_CAMPAIGN_SQL_PROOF") == "1", "synthetic PostgreSQL proof requires explicit opt-in")
class CampaignPostgresProof(unittest.TestCase):
    def test_restricted_application_role_can_run_representative_ddl(self):
        token = uuid.uuid4().hex
        name = "devcore-campaign-proof-" + token
        state = Path(tempfile.mkdtemp(prefix="devcore-campaign-proof-"))
        state.chmod(0o700)
        password = secrets.token_hex(32)
        secret_file = state / "admin-password"
        secret_file.write_text(password)
        secret_file.chmod(0o600)
        intent = state / "intent.json"
        def save_intent(data):
            pending = state / "intent.pending"
            with pending.open("w") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(data, stream)
                stream.flush()
                os.fsync(stream.fileno())
            pending.replace(intent)
            directory = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)

        save_intent({"name": name, "label": token, "image": IMAGE, "status": "creation-uncertain"})
        identifier = None
        clean = False

        def docker(*args, input_text=None, timeout=30):
            return subprocess.run(["docker", "--host", "unix:///var/run/docker.sock", *args], input=input_text, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)

        try:
            created = docker("create", "--pull", "never", "--name", name, "--label", f"{LABEL}={token}",
                             "--network", "none", "--tmpfs", "/var/lib/postgresql:rw,size=512m",
                             "--mount", f"type=bind,src={secret_file},dst=/run/admin-password,readonly",
                             "--env", "POSTGRES_PASSWORD_FILE=/run/admin-password", IMAGE)
            self.assertEqual(created.returncode, 0, "docker create failed; creation remains quarantined")
            identifier = created.stdout.strip()
            self.assertRegex(identifier, r"^[0-9a-f]{64}$")
            save_intent({"name": name, "label": token, "image": IMAGE,
                         "status": "created", "container_id": identifier})
            started = docker("start", identifier)
            self.assertEqual(started.returncode, 0, "synthetic container failed to start")
            for _ in range(60):
                ready = docker("exec", "--user", "postgres", identifier, "pg_isready", "-h", "127.0.0.1", "-q")
                if ready.returncode == 0:
                    break
                time.sleep(1)
            else:
                self.fail("synthetic PostgreSQL did not become ready")

            def sql(database, statement, succeeds=True):
                result = docker("exec", "-i", "--user", "postgres", identifier,
                                "psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", database,
                                input_text=statement)
                if succeeds:
                    self.assertEqual(result.returncode, 0, "synthetic SQL unexpectedly failed")
                else:
                    self.assertNotEqual(result.returncode, 0, "synthetic SQL unexpectedly succeeded")
                    self.assertIn("permission denied", result.stderr.lower())
                return result

            sql("postgres", "CREATE ROLE devcore_campaign_admin LOGIN;\n"
                "CREATE ROLE new_you_campaign_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;\n"
                "CREATE DATABASE new_you_campaign OWNER devcore_campaign_admin;\n"
                "REVOKE ALL ON DATABASE postgres FROM PUBLIC;\n"
                "REVOKE ALL ON DATABASE template1 FROM PUBLIC;\n"
                "REVOKE ALL ON DATABASE template0 FROM PUBLIC;\n"
                "REVOKE ALL ON DATABASE new_you_campaign FROM PUBLIC;\n"
                "GRANT CONNECT ON DATABASE new_you_campaign TO new_you_campaign_app;\n")
            sql("new_you_campaign", "REVOKE ALL ON SCHEMA public FROM PUBLIC;\n"
                "GRANT USAGE, CREATE ON SCHEMA public TO new_you_campaign_app;\n"
                "SET SESSION AUTHORIZATION new_you_campaign_app;\n"
                "CREATE TABLE public.synthetic_people (id bigint PRIMARY KEY, name text NOT NULL);\n"
                "CREATE FUNCTION public.synthetic_name_length(value text) RETURNS integer "
                "LANGUAGE sql IMMUTABLE AS 'SELECT length(value)';\n"
                "INSERT INTO public.synthetic_people VALUES (1, 'NewYou');\n"
                "DO $$ BEGIN IF public.synthetic_name_length((SELECT name FROM public.synthetic_people WHERE id = 1)) <> 6 "
                "THEN RAISE EXCEPTION 'incorrect result'; END IF; END $$;\n")
            for command in ("CREATE DATABASE forbidden", "CREATE ROLE forbidden", "GRANT devcore_campaign_admin TO new_you_campaign_app"):
                with self.subTest(command=command):
                    sql("new_you_campaign", "SET SESSION AUTHORIZATION new_you_campaign_app;\n" + command + ";\n", False)
            result = sql("new_you_campaign", "SELECT (datdba = (SELECT oid FROM pg_roles WHERE rolname = 'devcore_campaign_admin')) "
                         "AND NOT has_database_privilege('new_you_campaign_app', 'postgres', 'CONNECT') "
                         "AND NOT has_database_privilege('new_you_campaign_app', 'template1', 'CONNECT') "
                         "AND NOT EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid IN (m.roleid, m.member) "
                         "WHERE r.rolname = 'new_you_campaign_app') FROM pg_database WHERE datname = 'new_you_campaign';\n")
            self.assertRegex(result.stdout, r"\bt\b")
        finally:
            if identifier:
                inspected = docker("inspect", identifier)
                try:
                    info = json.loads(inspected.stdout)[0]
                    owned = (inspected.returncode == 0 and info["Id"] == identifier and
                             info["Config"]["Labels"].get(LABEL) == token and info["Image"] == IMAGE)
                except (ValueError, KeyError, IndexError, TypeError):
                    owned = False
                if owned:
                    removed = docker("rm", "-f", identifier)
                    absent = docker("inspect", identifier) if removed.returncode == 0 else None
                    clean = (absent is not None and absent.returncode != 0 and
                             "no such object" in absent.stderr.lower())
            if clean:
                shutil.rmtree(state)
            else:
                print(f"Synthetic container identity or cleanup uncertain; quarantine record: {intent}")
        self.assertTrue(clean, "synthetic resource cleanup is uncertain")
