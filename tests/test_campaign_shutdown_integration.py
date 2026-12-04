"""Opt-in proof against a disposable, network-disabled PostgreSQL container."""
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

IMAGE = 'sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873'
LABEL = 'io.devcore.campaign.synthetic-shutdown-test'
SOURCE = Path(__file__).resolve().parents[1] / 'bin/devcore-project'
DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']


def engine():
    code = SOURCE.read_text().split('# DEVCORE_VERIFY_PYTHON_BEGIN\n')[1].split('\n# DEVCORE_VERIFY_PYTHON_END')[0]
    ns = {'__name__': 'shutdown_integration'}
    exec(compile(code, str(SOURCE), 'exec'), ns)
    return ns


@unittest.skipUnless(os.environ.get('DEVCORE_CAMPAIGN_SHUTDOWN_PROOF') == '1', 'synthetic shutdown proof requires explicit opt-in')
class SyntheticShutdownProof(unittest.TestCase):
    def test_active_and_racing_clients_finish_without_forced_termination(self):
        token = uuid.uuid4().hex
        name = 'devcore-shutdown-proof-' + token
        state = Path(tempfile.mkdtemp(prefix='devcore-shutdown-proof-'))
        state.chmod(0o700)
        secret = state / 'password'
        secret.write_text(secrets.token_hex(32))
        secret.chmod(0o600)
        receipt = state / 'intent.json'
        identifier = None
        clean = False
        clients = []

        def record(status):
            pending = state / 'pending'
            with pending.open('w') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump({'name': name, 'label': token, 'image': IMAGE,
                           'container_id': identifier, 'status': status}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            pending.replace(receipt)
            fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
            try: os.fsync(fd)
            finally: os.close(fd)

        def docker(*args, input_text=None, timeout=30):
            return subprocess.run([*DOCKER, *args], input=input_text, text=True,
                                  capture_output=True, timeout=timeout)

        def sql(query):
            result = docker('exec', '-i', '--user', 'postgres', identifier, 'psql', '-XAt',
                            '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', 'postgres', input_text=query)
            if result.returncode: raise RuntimeError('synthetic SQL failed')
            return result.stdout.strip()

        def start_client(application):
            process = subprocess.Popen([*DOCKER, 'exec', '-i', '--user', 'postgres', identifier,
                                        'psql', '-XAt', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', 'postgres'],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            clients.append(process)
            process.stdin.write("SET application_name = '%s'; SELECT pg_sleep(4); SELECT 'finished';\n" % application)
            process.stdin.close()
            process.stdin = None
            for _ in range(100):
                if sql("SELECT count(*) FROM pg_stat_activity WHERE application_name = '%s' AND state = 'active';" % application) == '1':
                    return process
                if process.poll() is not None: self.fail('synthetic client exited before observation')
                time.sleep(.05)
            self.fail('synthetic client did not become active')

        def finish_client(process):
            stdout, _ = process.communicate(timeout=15)
            self.assertEqual(process.returncode, 0, 'synthetic client failed')
            self.assertIn('finished', stdout)

        record('creation-uncertain')
        try:
            created = docker('create', '--pull', 'never', '--name', name, '--label', LABEL + '=' + token,
                             '--network', 'none', '--tmpfs', '/var/lib/postgresql:rw,size=512m',
                             '--mount', f'type=bind,src={secret},dst=/run/admin-password,readonly',
                             '--env', 'POSTGRES_PASSWORD_FILE=/run/admin-password', IMAGE)
            self.assertEqual(created.returncode, 0, 'creation uncertain; retain receipt')
            identifier = created.stdout.strip()
            self.assertRegex(identifier, r'^[0-9a-f]{64}$')
            record('created')
            self.assertEqual(docker('start', identifier).returncode, 0)
            for _ in range(60):
                try:
                    if sql('SELECT 1;') == '1': break
                except RuntimeError: pass
                time.sleep(1)
            else: self.fail('synthetic server did not become ready')
            sql('CREATE ROLE devcore_campaign_admin SUPERUSER LOGIN;')
            api = engine()
            intent = {'container_id': identifier}
            calls = []
            race = []
            def run(argv, input=None):
                calls.append(argv)
                result = subprocess.run(argv, input=input, text=True, capture_output=True, timeout=30)
                if result.returncode: raise RuntimeError('synthetic command failed')
                if input and 'pg_stat_activity' in input and race == ['start']:
                    self.assertEqual(result.stdout.strip(), '0')
                    race.append(start_client('shutdown_race'))
                return result.stdout

            active = start_client('shutdown_active')
            with self.assertRaisesRegex(ValueError, 'active clients'):
                api['campaign_smart_shutdown'](run, intent, identifier, record)
            self.assertFalse(any('kill' in call for call in calls))
            finish_client(active)
            race.append('start')
            result = api['campaign_smart_shutdown'](run, intent, identifier, record, max_polls=40, sleep=lambda _: time.sleep(.25))
            finish_client(race[1])
            self.assertEqual(result['container_id'], identifier)
            signals = [call for call in calls if 'kill' in call]
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0][-3:], ['--signal', 'SIGTERM', identifier])
            self.assertFalse(any(any(arg in ('rm', 'stop', 'SIGKILL', '-f') for arg in call) for call in calls))
        finally:
            # Let any test client finish naturally. Never force-stop a container.
            for client in clients:
                if client.poll() is None:
                    try: client.communicate(timeout=15)
                    except subprocess.TimeoutExpired: pass
            if identifier:
                inspected = docker('inspect', identifier)
                try:
                    info = json.loads(inspected.stdout)[0]
                    owned = (inspected.returncode == 0 and info['Id'] == identifier and info['Image'] == IMAGE and
                             info['Config']['Labels'].get(LABEL) == token and info['State']['Running'] is False)
                except (ValueError, KeyError, IndexError, TypeError): owned = False
                if owned:
                    removed = docker('rm', identifier)
                    absent = docker('inspect', identifier) if removed.returncode == 0 else None
                    clean = absent is not None and absent.returncode != 0 and 'no such object' in absent.stderr.lower()
            if clean: shutil.rmtree(state)
            else: print(f'Synthetic resource cleanup uncertain; quarantine receipt: {receipt}')
        self.assertTrue(clean, 'synthetic resource cleanup uncertain')


if __name__ == '__main__': unittest.main()
