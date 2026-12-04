import json
import contextlib
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

SOURCE = Path(__file__).resolve().parents[1] / 'bin/devcore-project'

def engine():
    code = SOURCE.read_text().split('# DEVCORE_VERIFY_PYTHON_BEGIN\n')[1].split('\n# DEVCORE_VERIFY_PYTHON_END')[0]
    ns = {'__name__': 'verify_test'}
    exec(compile(code, str(SOURCE), 'exec'), ns)
    return ns

class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.api = engine()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.path = self.state / 'campaign-registry.json'
        m = dict(allocation_id='a'*32, generation='b'*32, volume_name='devcore-campaign-'+'a'*32,
                 expected_owner='devcore_campaign_admin', runtime_role='new_you_campaign_app', database='new_you_campaign',
                 marker='newyou-campaign:'+'a'*32, image_id='sha256:'+'c'*64, admin_file='/private/admin', port=55438,
                 expires_at=1)
        self.row = dict(version=1, state='ready', manifest=m, manifest_sha256=self.api['campaign_manifest_digest'](m),
                        container_id='d'*64, creation_nonce='e'*64, owner=['old-boot', 123, '1'])
        self.api['save'](self.path,self.row)
        self.reference='https://github.com/Carpe-Diem-Media/devcore-project/issues/256#issuecomment-17'
    def test_intent_is_exact_and_does_not_expire(self):
        intent=self.api['campaign_cleanup_intent'](self.row)
        self.assertEqual(intent['container_id'], 'd'*64)
        self.assertEqual(intent['creation_nonce'], 'e'*64)
        self.assertIn(self.api['campaign_cleanup_digest'](intent), self.api['campaign_cleanup_approval_text'](intent))
    def test_exact_owner_approval(self):
        intent=self.api['campaign_cleanup_intent'](self.row)
        data={'user':{'login':'JCSchoeman96'},'html_url':self.reference,
              'issue_url':'https://api.github.com/repos/Carpe-Diem-Media/devcore-project/issues/256',
              'body':self.api['campaign_cleanup_approval_text'](intent)}
        run=Mock(return_value=SimpleNamespace(returncode=0,stdout=json.dumps(data)))
        with patch.object(self.api['subprocess'],'run',run):
            self.api['campaign_cleanup_owner_approval'](intent,self.reference)
            self.assertEqual(run.call_args.args[0][:4], ['gh', 'api', '--hostname', 'github.com'])
            data['body'] += '\nspoof'
            run.return_value.stdout=json.dumps(data)
            with self.assertRaises(ValueError): self.api['campaign_cleanup_owner_approval'](intent,self.reference)
    def test_cleanup_calls_helper_under_exclusive_lock(self):
        def helper(row, reference, run, save, fence):
            self.assertEqual(reference, self.reference)
            with self.assertRaises(self.api['LockBusy']):
                with self.api['lock'](self.state / 'campaign-provision.lock', wait=0):
                    pass
            with fence(self.api['campaign_cleanup_intent'](row)) as proof:
                self.assertEqual(proof['fence'], 'held')
            return {'state': 'released'}
        with patch.dict(self.api, {'campaign_cleanup_resources': helper}):
            self.assertEqual(self.api['campaign_cleanup'](self.state, self.path, self.reference),
                             {'state': 'released'})
    def test_stale_in_use_quarantines(self):
        self.row['state'] = 'in_use'
        self.row['supervisor'] = ['old-boot', 123, '1']
        self.api['save'](self.path, self.row)
        with self.assertRaises(ValueError): self.api['campaign_cleanup'](self.state,self.path,self.reference)
        self.assertEqual(self.api['campaign_private_read'](self.path)['state'], 'quarantined')

    def test_abandoned_cleanup_quarantines(self):
        self.row['state']='cleanup_requested'
        self.api['save'](self.path,self.row)
        with self.assertRaises(ValueError): self.api['campaign_cleanup'](self.state,self.path,self.reference)
        self.assertEqual(self.api['campaign_private_read'](self.path)['state'],'quarantined')

class ConcreteTests(unittest.TestCase):
    def setUp(self):
        m = dict(allocation_id='a'*32, generation='b'*32, volume_name='devcore-campaign-'+'a'*32,
                 expected_owner='devcore_campaign_admin', runtime_role='new_you_campaign_app', database='new_you_campaign',
                 marker='newyou-campaign:'+'a'*32, image_id='sha256:'+'c'*64, admin_file='/private/admin', port=55438)
        self.row = dict(state='ready', manifest=m, manifest_sha256=__import__('hashlib').sha256(json.dumps(m, sort_keys=True, separators=(',', ':')).encode()).hexdigest(), container_id='d'*64, creation_nonce='e'*64)
        self.row['owner'] = ['old-boot', 123, '1']
        self.api = engine()
        self.api['tagged_processes'] = lambda _: iter(())
        self.intent = self.api['campaign_cleanup_intent'](self.row)
        self.url = 'https://github.com/Carpe-Diem-Media/devcore-project/issues/256#issuecomment-17'
        self.calls, self.saved = [], []
        self.mismatch = None
        self.pg_allow = True
        self.sessions = 0
        self.cluster_clients = 0
        self.container_exists = self.volume_exists = True
        self.running = True
    def save(self, row): self.saved.append(copy.deepcopy(row))
    @contextlib.contextmanager
    def fence(self, intent):
        self.calls.append('fence_enter')
        try:
            yield dict(allocation_id=intent['allocation_id'], generation=intent['generation'], fence='held')
        finally: self.calls.append('fence_exit')
    def mock_command(self, argv, input=None):
        if argv[0] == 'docker': argv = ['docker', *argv[3:]]
        self.calls.append((argv, input))
        i = self.intent
        if argv[:2] == ['gh','api']:
            assert argv[2:4] == ['--hostname', 'github.com']
            return json.dumps(dict(user={'login':'spoof' if self.mismatch == 'author' else 'JCSchoeman96'}, html_url=self.url,
                issue_url='https://api.github.com/repos/Carpe-Diem-Media/devcore-project/issues/256', body=self.api['campaign_cleanup_approval_text'](i)))
        labels = {'io.devcore.campaign.allocation':i['allocation_id'], 'io.devcore.campaign.generation':i['generation'],
                  'io.devcore.campaign.nonce': 'f'*64 if self.mismatch == 'nonce' else i['creation_nonce']}
        if argv[:3] == ['docker', 'container', 'inspect']:
            return json.dumps([dict(Id=i['container_id'], Image=i['image_id'], Config={'Labels':labels, 'Entrypoint':['docker-entrypoint.sh'], 'Cmd':['postgres']},
                RestartCount=0, HostConfig={'RestartPolicy': {'Name': 'no'}},
                State={'Running':self.running, 'Status':'running' if self.running else 'exited',
                       'Restarting':False, 'OOMKilled':False, 'Error':'', 'ExitCode':0,
                       'StartedAt':'2026-01-01T00:00:00Z', 'FinishedAt':'2026-01-01T00:01:00Z'},
                Mounts=[dict(Type='volume', Name=i['volume_name'], Destination='/var/lib/postgresql', RW=True),
                        dict(Type='bind', Source='/private/admin', Destination='/run/admin-password', RW=False)],
                NetworkSettings={'Ports': {'5432/tcp':[{'HostIp':'127.0.0.1','HostPort':'55438'}]}})])
        if argv[:3] == ['docker', 'volume', 'inspect']:
            return json.dumps([dict(Name=i['volume_name'], Labels=labels)])
        if argv[:2] == ['docker','exec']:
            if 'pg_stat_activity' in input and 'pg_backend_pid()' in input:
                return str(self.cluster_clients)
            return json.dumps(dict(database=i['database'], owner=i['owner'], marker='wrong' if self.mismatch == 'marker' else i['marker'],
                runtime_role=i['runtime_role'], runtime_flags_ok=True, runtime_memberships=0, allow_connections=self.pg_allow, sessions=self.sessions))
        if argv[:2] == ['docker','kill']:
            self.assertEqual(self.saved[-1]['cleanup_step'], 'smart_shutdown_submitted')
            if self.mismatch == 'uncertain': raise TimeoutError()
            self.running = False
            return i['container_id']
        if argv[:2] == ['docker','rm']:
            if self.mismatch == 'uncertain': raise TimeoutError()
            self.container_exists = False
            if self.mismatch == 'nonce_later': self.mismatch = 'nonce'
            return i['container_id']
        if argv[:3] == ['docker','container','ls']: return i['container_id'] if self.container_exists else ''
        if argv[:3] == ['docker','volume','rm']: self.volume_exists = False; return i['volume_name']
        if argv[:3] == ['docker','volume','ls']: return i['volume_name'] if self.volume_exists else ''
        raise AssertionError(argv)
    def execute(self): return self.api['campaign_cleanup_resources'](self.row, self.url, self.mock_command, self.save, self.fence)
    def test_cleanup_success(self):
        self.row['run_intent'] = {'argv': ['private-command', '/secret/file']}
        self.row['approval'] = {'url': 'private-approval'}
        result = self.execute()
        self.assertEqual(result, {'state': 'released', 'allocation_id': self.intent['allocation_id'],
                                  'generation': self.intent['generation'], 'container_id': self.intent['container_id']})
        self.assertEqual(self.row['state'], 'released')
        self.assertEqual(self.saved[-1]['run_intent'], self.row['run_intent'])
        printed = json.dumps(result)
        for private in ('manifest', 'approval', 'run_intent', 'private-command', '/secret/file', '/private/admin'):
            self.assertNotIn(private, printed)
        calls = [x[0] for x in self.calls if isinstance(x, tuple)]
        self.assertIn(['docker', 'kill', '--signal', 'SIGTERM', self.intent['container_id']], calls)
        self.assertIn(['docker', 'rm', self.intent['container_id']], calls)
        self.assertFalse(any('-f' in call or 'SIGKILL' in call for call in calls))
        self.assertLess(calls.index(['docker', 'kill', '--signal', 'SIGTERM', self.intent['container_id']]), calls.index(['docker', 'rm', self.intent['container_id']]))
        idx = calls.index(['docker','volume','rm', self.intent['volume_name']])
        self.assertEqual(calls[idx-1][:3], ['docker','volume','inspect'])
        self.assertEqual(self.calls[-1], 'fence_exit')
        self.assertEqual(self.saved[0]['cleanup_step'], 'intent_recorded')
    def test_live_supervisor_blocks_retained_cleanup(self):
        self.row['state'] = 'retained'
        self.row['supervisor'] = self.api['process_identity'](__import__('os').getpid())
        with self.assertRaises(ValueError): self.execute()
        self.assertEqual(self.row['state'], 'quarantined')
        self.assertFalse(any(isinstance(x, tuple) and x[0][:2] == ['docker','rm'] for x in self.calls))
    def test_missing_supervisor_blocks_retained_cleanup(self):
        self.row['state'] = 'retained'
        with self.assertRaises(ValueError): self.execute()
        self.assertEqual(self.row['state'], 'quarantined')
    def test_tagged_descendant_blocks_cleanup(self):
        self.api['tagged_processes'] = lambda _: iter([['boot', 123, '1']])
        with self.assertRaises(ValueError): self.execute()
        self.assertEqual(self.row['state'], 'quarantined')
        self.assertFalse(any(isinstance(x, tuple) and x[0][:2] == ['docker','rm'] for x in self.calls))

    def test_live_session_quarantines(self):
        self.sessions = 1
        with self.assertRaises(ValueError): self.execute()
        self.assertEqual(self.row['state'], 'quarantined')
        self.assertFalse(any(isinstance(x, tuple) and (x[1] or '').startswith('ALTER') for x in self.calls))
        self.assertFalse(any(isinstance(x, tuple) and x[0][:2] == ['docker','rm'] for x in self.calls))
    def test_client_in_another_database_blocks_shutdown(self):
        self.cluster_clients = 1
        with self.assertRaises(ValueError): self.execute()
        self.assertEqual(self.row['state'], 'quarantined')
        self.assertFalse(any(isinstance(x, tuple) and x[0][:2] in (['docker', 'kill'], ['docker', 'rm']) for x in self.calls))

    def test_bad_marker_prevents_alter(self):
        self.mismatch = 'marker'
        with self.assertRaises(ValueError): self.execute()
        self.assertFalse(any(isinstance(x, tuple) and (x[1] or '').startswith('ALTER') for x in self.calls))
    def test_nonce_changed_before_volume_removal(self):
        self.mismatch = 'nonce_later'
        with self.assertRaises(ValueError): self.execute()
        self.assertEqual(self.row['state'], 'quarantined')
        self.assertFalse(any(isinstance(x, tuple) and x[0][:3] == ['docker','volume','rm'] for x in self.calls))
    def test_timeout_quarantines_and_forbids_retry(self):
        self.mismatch = 'uncertain'
        with self.assertRaises(TimeoutError): self.execute()
        self.assertEqual(self.row['state'], 'quarantined')
        with self.assertRaises(ValueError): self.execute()
    def test_spoof_owner_denied_before_changes(self):
        self.mismatch = 'author'
        with self.assertRaises(ValueError): self.execute()
        self.assertEqual(self.row['state'], 'ready')
        self.assertEqual(len(self.calls), 1)
    def test_abandoned_intent_quarantined(self):
        self.row['state'] = 'cleanup_requested'
        self.api['campaign_quarantine_interrupted_cleanup'](self.row, self.save)
        self.assertEqual(self.row['state'], 'quarantined')


if __name__ == '__main__': unittest.main()
