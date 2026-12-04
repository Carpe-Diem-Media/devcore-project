import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'bin/devcore-project'


def engine():
    code = SOURCE.read_text().split('# DEVCORE_VERIFY_PYTHON_BEGIN\n')[1].split('\n# DEVCORE_VERIFY_PYTHON_END')[0]
    ns = {'__name__': 'verify_test'}
    exec(compile(code, str(SOURCE), 'exec'), ns)
    return ns


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.ns = engine()
        self.manifest = {'allocation_id':'a'*32, 'generation':'b'*32,
            'volume_name':'devcore-campaign-'+'a'*32, 'container_name':'devcore-campaign-'+'b'*32,
            'image_id':'sha256:'+'c'*64, 'port':55438, 'admin_file':str(self.state/'secrets'/'admin'),
            'app_file':str(self.state/'secrets'/'app'), 'expected_owner':'devcore_campaign_admin',
            'database':'new_you_campaign', 'runtime_role':'new_you_campaign_app', 'marker':'newyou-campaign:'+'a'*32}
        self.path = self.state/'campaign-registry.json'
        self.row={'version':1,'state':'authorized','manifest':self.manifest,
                  'manifest_sha256':self.ns['campaign_manifest_digest'](self.manifest), 'approval':{'url':'approved','author':'JCSchoeman96'}}
        self.ns['save'](self.path,self.row)
        self.ns['campaign_validate_proposal'] = lambda *_: None
        self.real_verify_sources = self.ns['campaign_verify_sources']
        self.ns['campaign_verify_sources'] = lambda *_: None
        self.real_preflight = self.ns['campaign_provision_preflight']
        self.ns['campaign_provision_preflight'] = lambda *_: None
        self.ns['campaign_owner_approval'] = lambda *_: {'url':'approved'}
        self.patches = [patch.object(self.ns['shutil'], 'which', return_value='/usr/bin/psql'), patch.object(self.ns['socket'], 'socket'), patch.object(self.ns['secrets'], 'token_hex', side_effect=['e'*64,'1'*64,'2'*64])]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.events=[]
        self.inputs=[]
        self.psql_queries=[]
        self.ns['command']=self.command

    def command(self, argv, **kwargs):
        if kwargs.get("data"):
            self.inputs.append(kwargs["data"])
        self.assertNotIn("1" * 64, " ".join(argv))
        self.assertNotIn("2" * 64, " ".join(argv))
        a=argv[3:] if argv[0]=='docker' else argv
        row=json.loads(self.path.read_text())
        self.events.append((a,row['state'],row.get('volume_creation'),row.get('container_creation')))
        labels={'io.devcore.campaign.allocation':'a'*32,'io.devcore.campaign.generation':'b'*32,'io.devcore.campaign.nonce':'e'*64}
        volume={'Name':self.manifest['volume_name'],'Labels':labels}
        if a[:2]==('image','inspect'): return json.dumps([{'Id':self.manifest['image_id']}])
        if a[:2] in [('volume','ls'),('container','ls')]: return ''
        if a[:2]==('volume','create'):
            self.assertEqual(row['volume_creation'],'uncertain')
            return self.manifest['volume_name']
        if a[:2]==('volume','inspect'): return json.dumps([volume])
        if a[0]=='create':
            self.assertEqual(row['container_creation'],'uncertain')
            self.assertEqual(a[-1],self.manifest['image_id'])
            self.assertEqual(a[a.index('--pull')+1],'never')
            return 'd'*64
        if a[:2]==('container','inspect'):
            return json.dumps([{'Id':'d'*64,'Image':self.manifest['image_id'],'Config':{'Labels':labels},
                'Mounts':[{'Type':'volume','Name':volume['Name'],'Destination':'/var/lib/postgresql','RW':True},
                          {'Type':'bind','Source':self.manifest['admin_file'],'Destination':'/run/admin-password','RW':False}],
                'NetworkSettings':{'Ports':{'5432/tcp':[{'HostIp':'127.0.0.1','HostPort':'55438'}]}}}])
        if a[0]=='port': return '127.0.0.1:55438'
        if a[0]=='exec' and a[-2:-1] == ('-c',) and 'aclexplode' in a[-1]: return 't'
        if a[0]=='psql':
            self.psql_queries.append(a[-1])
            if 'has_schema_privilege' in a[-1]: return 't'
            return json.dumps({'database':'new_you_campaign','current_user':'new_you_campaign_app',
                'session_user':'new_you_campaign_app','owner':'devcore_campaign_admin','marker':self.manifest['marker'],
                'server_version_num':180006,'memberships':[], 'role_flags':{'rolcanlogin':True,'rolsuper':False,
                'rolcreatedb':False,'rolcreaterole':False,'rolreplication':False,'rolbypassrls':False}})
        return ''

    def test_mock_success_and_durable_intents(self):
        result=self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(result['state'],'ready')
        self.assertEqual(json.loads(self.path.read_text())['container_id'],'d'*64)
        for key in ('admin_file','app_file'):
            self.assertEqual(Path(self.manifest[key]).stat().st_mode & 0o777,0o600)
        self.assertNotEqual(Path(self.manifest['admin_file']).read_text(),Path(self.manifest['app_file']).read_text())
        self.assertTrue(any('REVOKE ALL ON SCHEMA public FROM PUBLIC' in sql and 'GRANT USAGE, CREATE ON SCHEMA public' in sql for sql in self.inputs))
        self.assertTrue(any('NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS' in sql for sql in self.inputs))
        self.assertTrue(any("'USAGE') AND has_schema_privilege(current_user, 'public', 'CREATE')" in sql for sql in self.psql_queries))
        self.assertTrue(any('m.member=app.oid OR m.roleid=app.oid' in sql for sql in self.psql_queries))

    def test_uncertain_create_is_quarantined_and_not_cleaned(self):
        original=self.ns['command']
        def fail(argv,**kw):
            if argv[3:5]==('volume','create'): raise TimeoutError()
            return original(argv,**kw)
        self.ns['command']=fail
        with self.assertRaises(TimeoutError): self.ns['campaign_provision'](self.state,self.path)
        row=json.loads(self.path.read_text())
        self.assertEqual((row['state'],row['volume_creation']),('quarantined','uncertain'))
        self.assertFalse(any('rm' in x[0] for x in self.events))
        count=len(self.events)
        with self.assertRaises(ValueError): self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(len(self.events),count)

    def test_occupied_port_quarantines_without_docker(self):
        self.ns['socket'].socket.return_value.__enter__.return_value.bind.side_effect=OSError('in use')
        with self.assertRaises(OSError): self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(self.events,[])
        self.assertEqual(json.loads(self.path.read_text())['state'],'quarantined')

    def test_concurrent_provision_is_serialized(self):
        entered, resume = threading.Event(), threading.Event()
        original=self.ns['command']
        def slow(argv, **kw):
            if argv[3:5] == ('image','inspect'):
                entered.set()
                self.assertTrue(resume.wait(3))
            return original(argv,**kw)
        self.ns['command']=slow
        results=[]
        def run():
            try: results.append(self.ns['campaign_provision'](self.state,self.path)['state'])
            except ValueError: results.append('rejected')
        first=threading.Thread(target=run)
        second=threading.Thread(target=run)
        first.start()
        self.assertTrue(entered.wait(3))
        second.start()
        time.sleep(.1)
        self.assertEqual(results,[])
        resume.set()
        first.join(3); second.join(3)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertCountEqual(results,['ready','rejected'])

    def test_nonce_mismatch_quarantines_before_container(self):
        original=self.ns['command']
        def mismatch(argv,**kw):
            value=original(argv,**kw)
            if argv[3:5] == ('volume','inspect'):
                volume=json.loads(value)
                volume[0]['Labels']['io.devcore.campaign.nonce']='wrong'
                return json.dumps(volume)
            return value
        self.ns['command']=mismatch
        with self.assertRaises(ValueError): self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(json.loads(self.path.read_text())['state'],'quarantined')
        self.assertFalse(any(x[0][0]=='create' for x in self.events))

    def test_installed_executable_matches_separate_approved_checkout(self):
        executable=self.state/'installed'/'bin'/'devcore-project'
        executable.parent.mkdir(parents=True)
        executable.write_text('dummy executable')
        devcore=self.state/'source'/'devcore'
        project=self.state/'project'
        devcore.mkdir(parents=True)
        project.mkdir()
        self.ns['VERIFY_EXECUTABLE']=str(executable)
        self.ns['campaign_source_candidate']=lambda root: {'head':'d'*40,'tree':'e'*40} if root==project else {'head':'c'*40,'tree':'f'*40}
        self.ns['campaign_git']=lambda root, *args: executable.read_bytes()
        manifest={'executable_sha256':self.ns['hashlib'].sha256(executable.read_bytes()).hexdigest(),
                  'devcore_source':'c'*40,'devcore_root':str(devcore), 'project_source':'d'*40,
                  'project_tree':'e'*40,'project_root':str(project)}
        self.real_verify_sources(manifest)
        for key, value in (('executable_sha256','0'*64),('devcore_source','0'*40),('project_source','0'*40),('project_tree','0'*40)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.real_verify_sources({**manifest,key:value})
        self.ns['campaign_git']=lambda *_: b'malicious committed executable'
        with self.assertRaisesRegex(ValueError, 'commit does not match'):
            self.real_verify_sources(manifest)

    def test_non_git_root_fails_closed(self):
        with self.assertRaisesRegex(ValueError, 'source repository'):
            self.ns['campaign_source_candidate'](self.state)

    def test_source_is_rechecked_before_ready(self):
        calls=[]
        self.ns['campaign_verify_sources']=lambda _: calls.append('checked')
        self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(calls,['checked','checked'])

    def test_unverified_preflight_blocks_before_side_effects(self):
        self.ns['campaign_provision_preflight'] = self.real_preflight
        with self.assertRaisesRegex(ValueError, 'password mount'):
            self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(self.events,[])
        self.assertFalse((self.state/'secrets').exists())
        self.assertEqual(json.loads(self.path.read_text())['state'],'authorized')

    def test_preflight_requires_tested_image_daemon_and_uid(self):
        image='sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873'
        info={'ID':'79b0bcce-8563-4f9d-aa70-3cf49f74956e',
              'SecurityOptions':['name=apparmor','name=seccomp,profile=builtin','name=cgroupns']}
        self.ns['command']=lambda *_args,**_kwargs: json.dumps(info)
        with patch.object(self.ns['os'], 'getuid', return_value=1000):
            self.real_preflight({'image_id':image})
            for mutation in ({**info,'ID':'different'}, {**info,'SecurityOptions':['name=rootless']},
                             {**info,'SecurityOptions':None}):
                self.ns['command']=lambda *_args, value=mutation, **_kwargs: json.dumps(value)
                with self.assertRaises(ValueError): self.real_preflight({'image_id':image})
        with patch.object(self.ns['os'], 'getuid', return_value=1001):
            with self.assertRaises(ValueError): self.real_preflight({'image_id':image})

    def test_interrupted_preparation_quarantines_without_docker(self):
        self.row['state']='preparing'
        self.ns['save'](self.path,self.row)
        with self.assertRaises(ValueError): self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(json.loads(self.path.read_text())['state'],'quarantined')
        self.assertEqual(self.events,[])

    def test_missing_psql_blocks_before_side_effects(self):
        with patch.object(self.ns['shutil'], 'which', return_value=None):
            with self.assertRaisesRegex(ValueError, 'psql'):
                self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(self.events,[])
        self.assertFalse((self.state/'secrets').exists())

    def test_missing_either_schema_privilege_quarantines(self):
        for missing in ('USAGE', 'CREATE'):
            with self.subTest(missing=missing):
                original=self.ns['command']
                def deny(argv, **kw):
                    if argv[0]=='psql' and 'has_schema_privilege' in argv[-1]:
                        self.assertIn("'USAGE') AND has_schema_privilege(current_user, 'public', 'CREATE')", argv[-1])
                        return 'f'
                    return original(argv,**kw)
                self.ns['command']=deny
                with self.assertRaisesRegex(ValueError, 'schema privileges'):
                    self.ns['campaign_provision'](self.state,self.path)
                self.assertEqual(json.loads(self.path.read_text())['state'],'quarantined')
                # Each case uses a fresh registry and dummy secret directory.
                for path in (Path(self.manifest['admin_file']), Path(self.manifest['app_file'])): path.unlink()
                Path(self.manifest['admin_file']).parent.rmdir()
                self.ns['save'](self.path,self.row)
                self.ns['secrets'].token_hex.side_effect=['e'*64,'1'*64,'2'*64]
                self.ns['command']=original

    def test_public_acl_failure_quarantines(self):
        original=self.ns['command']
        def deny(argv,**kw):
            if argv[0]=='docker' and 'aclexplode' in argv[-1]: return 'f'
            return original(argv,**kw)
        self.ns['command']=deny
        with self.assertRaisesRegex(ValueError, 'PUBLIC privileges'):
            self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(json.loads(self.path.read_text())['state'],'quarantined')

    def test_missing_authorization_never_calls_docker(self):
        self.row['state']='requested'
        self.ns['save'](self.path,self.row)
        with self.assertRaises(ValueError): self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(self.events,[])
        self.assertFalse((self.state/'secrets').exists())

    def test_approval_failure_never_calls_docker(self):
        self.ns['campaign_owner_approval']=lambda *_: (_ for _ in ()).throw(ValueError('denied'))
        with self.assertRaises(ValueError): self.ns['campaign_provision'](self.state,self.path)
        self.assertEqual(self.events,[])
        self.assertFalse((self.state/'secrets').exists())

if __name__=='__main__': unittest.main()
