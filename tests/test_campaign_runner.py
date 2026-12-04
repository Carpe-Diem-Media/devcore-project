import json
import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from test_campaign_provision import engine


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.ns = engine()
        self.manifest = {'allocation_id': 'a'*32, 'generation': 'b'*32,
            'project_root': str(self.state), 'expires_at': 9999999999,
            'app_file': str(self.state/'password'), 'database': 'new_you_campaign',
            'runtime_role': 'new_you_campaign_app', 'expected_owner': 'devcore_campaign_admin',
            'marker': 'newyou-campaign:'+'a'*32, 'volume_name': 'devcore-campaign-'+'a'*32,
            'image_id': 'sha256:'+'c'*64, 'port': 55438}
        self.row = {'version': 1, 'state': 'ready', 'manifest': self.manifest,
            'manifest_sha256': self.ns['campaign_manifest_digest'](self.manifest),
            'approval': {'author': 'JCSchoeman96', 'url': 'create'},
            'container_id': 'd'*64, 'creation_nonce': 'e'*64}
        self.intent = {'version': 1, 'action': 'run', 'manifest_sha256': self.row['manifest_sha256'],
            'allocation_id': 'a'*32, 'generation': 'b'*32, 'argv': ['/bin/true'], 'expires_at': 9999999998}
        self.registry, self.manifest_path, self.intent_path = (self.state/x for x in ('registry', 'manifest', 'intent'))
        for path, obj in ((self.registry, self.row), (self.manifest_path, self.manifest), (self.intent_path, self.intent)):
            self.ns['save'](path, obj)
        self.ns['campaign_validate_proposal'] = lambda *a, **kw: None
        self.ns['campaign_verify_sources'] = lambda *a: None
        self.ns['campaign_verify_binding'] = lambda *a: None
        self.ns['campaign_owner_approval'] = lambda *a: {'author': 'JCSchoeman96', 'url': 'create'}
        self.ns['campaign_run_owner_approval'] = lambda *a: {'author': 'JCSchoeman96', 'url': 'run'}
        (self.state/'password').write_text('test-password')
        (self.state/'password').chmod(0o600)
        self.ns['command'] = lambda *a, **kw: '{}'
        self.ns['campaign_verify_database'] = lambda *a: None
        self.ns['campaign_sql'] = lambda *a: '0'
        self.ns['campaign_check_container'] = lambda *a: None
        self.ns['campaign_check_volume'] = lambda *a: None
        self.ns['campaign_check_database'] = lambda *a: {'allow_connections': True, 'sessions': 0}
        self.ns['process_identity'] = lambda pid: ['boot', pid, '1']
        self.result = (0, True)
        outer = self
        class Supervisor:
            def __init__(self, generation): self.generation = generation
            def launch_guarded(self, argv, env, cwd, deadline, guard):
                outer.assertEqual(argv, ['/bin/true'])
                outer.assertEqual(env['MIX_ENV'], 'dev')
                outer.assertNotIn('PAYSTACK_SECRET_KEY', env)
                guard(['boot', 2, '1'], ['boot', 3, '1'], self.generation)
                outer.assertEqual(json.loads(outer.registry.read_text())['state'], 'in_use')
                return ['boot', 3, '1'], object()
            def wait_guarded(self, *args): return outer.result
        self.ns['CampaignProcessSupervisor'] = Supervisor

    def run_campaign(self):
        return self.ns['campaign_run'](self.state, self.registry, self.intent_path, 'run')

    def test_success_is_retained_after_drain(self):
        self.assertEqual(self.run_campaign()['state'], 'retained')
        self.assertEqual(json.loads(self.registry.read_text())['state'], 'retained')

    def test_uncertain_drain_quarantines(self):
        self.result = (0, False)
        with self.assertRaises(ValueError): self.run_campaign()
        self.assertEqual(json.loads(self.registry.read_text())['state'], 'quarantined')

    def test_mismatched_intent_never_launches(self):
        self.intent['generation'] = 'c'*32
        self.ns['save'](self.intent_path, self.intent)
        with self.assertRaises(ValueError): self.run_campaign()
        self.assertEqual(json.loads(self.registry.read_text())['state'], 'ready')

    def test_nonzero_exit_quarantines(self):
        self.result = (1, True)
        with self.assertRaises(ValueError): self.run_campaign()
        self.assertEqual(json.loads(self.registry.read_text())['state'], 'quarantined')

    def test_expired_intent_rejected(self):
        self.intent['expires_at'] = 1
        self.ns['save'](self.intent_path, self.intent)
        with self.assertRaises(ValueError): self.run_campaign()

    def test_database_busy_rejected_before_launch(self):
        self.ns['campaign_check_database'] = lambda *a: {'allow_connections': True, 'sessions': 1}
        with self.assertRaises(ValueError): self.run_campaign()
        self.assertEqual(json.loads(self.registry.read_text())['state'], 'quarantined')

    def test_guard_failure_quarantines(self):
        calls = []
        def verify(*args):
            calls.append(1)
            if len(calls) == 2: raise ValueError('changed source')
        self.ns['campaign_verify_sources'] = verify
        with self.assertRaises(ValueError): self.run_campaign()
        self.assertEqual(json.loads(self.registry.read_text())['state'], 'quarantined')

    def test_read_only_intent_and_approval_text(self):
        self.ns['campaign_state_existing'] = lambda: self.state
        self.ns['save'](self.state/'campaign-registry.json', self.row)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.ns['campaign_main'](['run-intent', '--expires-at', '9999999998', '--', '/bin/true'])
        intent = json.loads(output.getvalue())
        self.assertEqual(intent, self.intent)
        self.ns['save'](self.intent_path, intent)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.ns['campaign_main'](['run-approval-text', '--intent', str(self.intent_path)])
        self.assertEqual(output.getvalue().strip(), self.ns['campaign_run_approval_text'](intent))

    def test_run_cli_forwards_intent_and_approval(self):
        self.ns['campaign_state_existing'] = lambda: self.state
        observed = []
        self.ns['campaign_run'] = lambda *args: observed.append(args) or {'state': 'retained'}
        with contextlib.redirect_stdout(io.StringIO()):
            self.ns['campaign_main'](['run', '--intent', str(self.intent_path), '--approval', 'approved'])
        self.assertEqual(observed, [(self.state, self.state / 'campaign-registry.json',
                                     str(self.intent_path), 'approved')])

    def test_bad_database_identity_quarantines_without_launch(self):
        def fail(*args): raise ValueError('marker mismatch')
        self.ns['campaign_check_database'] = fail
        self.ns['CampaignProcessSupervisor'] = lambda *args: self.fail('unexpected launch')
        with self.assertRaises(ValueError): self.run_campaign()
        self.assertEqual(json.loads(self.registry.read_text())['state'], 'quarantined')
