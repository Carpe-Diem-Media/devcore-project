import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'bin/devcore-project'
code = SOURCE.read_text().split('# DEVCORE_VERIFY_PYTHON_BEGIN\n')[1].split('\n# DEVCORE_VERIFY_PYTHON_END')[0]
engine = {'__name__': 'campaign_recovery_test'}
exec(compile(code, str(SOURCE), 'exec'), engine)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.pwd = patch.object(engine['pwd'], 'getpwuid', return_value=type('User', (), {'pw_dir': str(self.home)})())
        self.pwd.start()
        self.addCleanup(self.pwd.stop)
        self.state = self.home / '.local/state/devcore-verification-v1'
        self.state.mkdir(parents=True, mode=0o700)
        self.path = self.state / 'campaign-registry.json'
        a, g = 'a' * 32, 'b' * 32
        self.manifest = {'version': 1, 'allocation_id': a, 'generation': g, 'issued_at': 1, 'expires_at': 2,
          'devcore_source': 'c'*40, 'devcore_root': str(self.home), 'project_source': 'd'*40,
          'project_tree': 'e'*40, 'project_root': str(self.home), 'executable_sha256': 'f'*64,
          'image_id': 'sha256:'+'1'*64, 'container_name': 'devcore-campaign-'+g,
          'volume_name': 'devcore-campaign-'+a, 'port': 55438,
          'admin_file': str(self.state / ('campaign-secrets-'+a) / 'admin-password'),
          'app_file': str(self.state / ('campaign-secrets-'+a) / 'app-password'),
          'expected_owner': 'devcore_campaign_admin', 'database': 'new_you_campaign',
          'runtime_role': 'new_you_campaign_app', 'marker': 'newyou-campaign:'+a}
        self.row = {'version': 1, 'state': 'preparing', 'manifest': self.manifest,
                    'manifest_sha256': engine['campaign_manifest_digest'](self.manifest),
                    'owner': ['old-boot', 123, '1'], 'volume_creation': 'uncertain',
                    'container_creation': 'not-submitted', 'evidence': {'existing': 'preserved'}}
        self.write()

    def write(self):
        engine['save'](self.path, self.row)

    def read(self):
        return json.loads(self.path.read_text())

    def test_status_is_read_only_and_works_after_expiry(self):
        before = self.path.read_bytes()
        result = engine['campaign_status'](self.state, self.path)
        self.assertEqual(result['state'], 'preparing')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.state / 'campaign-provision.lock').exists())

    def test_recovery_quarantines_and_preserves_evidence(self):
        with patch.dict(engine, {'tagged_processes': lambda _: iter([['boot', 55, '7']])}):
            result = engine['campaign_recover'](self.state, self.path)
        self.assertEqual(result['state'], 'quarantined')
        saved = self.read()
        self.assertEqual(saved['evidence'], {'existing': 'preserved'})
        self.assertEqual(saved['volume_creation'], 'uncertain')
        self.assertEqual(saved['recovery']['tagged_processes'], [['boot', 55, '7']])

    def test_live_owner_is_not_quarantined(self):
        self.row['owner'] = engine['process_identity'](os.getpid())
        self.write()
        with patch.dict(engine, {'tagged_processes': lambda _: iter(())}):
            result = engine['campaign_recover'](self.state, self.path)
        self.assertEqual(result['state'], 'preparing')
        self.assertEqual(self.read()['state'], 'preparing')

    def test_interrupted_in_use_and_cleanup_quarantine(self):
        for state in ('in_use', 'cleanup_requested'):
            with self.subTest(state=state):
                self.row['state'] = state
                self.row['supervisor'] = ['old-boot', 123, '1']
                self.write()
                with patch.dict(engine, {'tagged_processes': lambda _: iter(())}):
                    engine['campaign_recover'](self.state, self.path)
                self.assertEqual(self.read()['state'], 'quarantined')

    def test_real_tagged_process_is_observed_and_not_signalled(self):
        env = dict(os.environ, DEVCORE_VERIFY_GENERATION=self.manifest['generation'])
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], env=env)
        self.addCleanup(lambda: (child.terminate(), child.wait()) if child.poll() is None else None)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not list(engine['tagged_processes'](self.manifest['generation'])):
            time.sleep(.01)
        result = engine['campaign_recover'](self.state, self.path)
        self.assertIn(child.pid, [item[1] for item in result['recovery']['tagged_processes']])
        self.assertIsNone(child.poll())

    def test_reused_pid_and_scan_error_quarantine(self):
        self.row['owner'] = engine['process_identity'](os.getpid())
        self.row['owner'][2] = str(int(self.row['owner'][2]) + 1)
        self.write()
        def fail(_):
            raise PermissionError('unavailable')
        with patch.dict(engine, {'tagged_processes': fail}):
            result = engine['campaign_recover'](self.state, self.path)
        self.assertEqual(result['state'], 'quarantined')
        self.assertEqual(result['recovery']['scan_status'], 'unavailable')

    def test_unreadable_owner_is_recorded_as_unknown_and_quarantined(self):
        self.row['owner'] = [engine['BOOT'], 424242, '1']
        self.write()
        with patch.dict(engine, {'process_identity': lambda _: None, 'tagged_processes': lambda _: iter(())}), \
             patch.object(engine['os'], 'kill', side_effect=PermissionError):
            result = engine['campaign_recover'](self.state, self.path)
        self.assertEqual(result['state'], 'quarantined')
        self.assertIsNone(result['recovery']['owner_live'])

    def test_bad_registry_identity_rejected_in_status(self):
        self.row['manifest_sha256'] = '0' * 64
        self.write()
        with self.assertRaises(ValueError):
            engine['campaign_status'](self.state, self.path)

    def test_modified_manifest_is_rejected_without_mutation(self):
        self.row['manifest']['port'] = 1
        self.write()
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            engine['campaign_recover'](self.state, self.path)
        self.assertEqual(before, self.path.read_bytes())


if __name__ == '__main__':
    unittest.main()
