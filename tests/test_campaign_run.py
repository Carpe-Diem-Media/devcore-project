import json
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'bin/devcore-project'

def engine():
    code = SOURCE.read_text().split('# DEVCORE_VERIFY_PYTHON_BEGIN\n')[1].split('\n# DEVCORE_VERIFY_PYTHON_END')[0]
    ns = {'__name__': 'verify_test'}
    exec(compile(code, str(SOURCE), 'exec'), ns)
    return ns

class BindingTests(unittest.TestCase):
    def setUp(self):
        self.api = engine()
        self.manifest = {'project_root': '/project', 'project_source': 'a' * 40}

    def test_accepts_exact_committed_binding(self):
        self.api['campaign_git'] = lambda *args: b'{"contract":"newyou-retained-campaign-v1"}'
        self.api['campaign_verify_binding'](self.manifest)

    def test_rejects_extra_or_duplicate_fields(self):
        for data in (b'{"contract":"newyou-retained-campaign-v1", "other": true}',
                     b'{"contract":"bad", "contract":"newyou-retained-campaign-v1"}'):
            self.api['campaign_git'] = lambda *args: data
            with self.assertRaises(ValueError):
                self.api['campaign_verify_binding'](self.manifest)

    def test_run_requires_explicit_intent_and_approval(self):
        with self.assertRaises(SystemExit):
            self.api['campaign_main'](['run'])

if __name__ == '__main__': unittest.main()

class RuntimeEnvironmentTests(unittest.TestCase):
    def setUp(self): self.api = engine()
    def test_runtime_environment_is_allowlisted_and_contains_no_password(self):
        manifest = {'generation':'b'*32, 'app_file':'/private/app'}
        row = {'manifest': manifest, 'manifest_sha256':'c'*64,
               'approval': {'url': 'https://example.invalid/approval'}}
        env = self.api['campaign_run_environment'](row, '/private/manifest')
        self.assertEqual(env, {'DEVCORE_CAMPAIGN_MANIFEST_PATH':'/private/manifest',
                               'DEVCORE_CAMPAIGN_MANIFEST_SHA256':'c'*64,
                               'DEVCORE_CAMPAIGN_PASSWORD_FILE':'/private/app',
                               'DEVCORE_CAMPAIGN_AUTHORIZATION_ID':'https://example.invalid/approval',
                               'DEVCORE_VERIFY_GENERATION':'b'*32})

class ProcessTests(unittest.TestCase):
    def test_unreadable_live_pid_is_not_treated_as_absent(self):
        api = engine()
        identity = [api['BOOT'], 424242, '1']
        with patch.dict(api, {'process_identity': lambda _: None}), patch.object(api['os'], 'kill', return_value=None):
            with self.assertRaisesRegex(ValueError, 'uncertain'):
                api['campaign_process_identity_live'](identity)

    def test_absent_and_reused_pid_are_not_the_recorded_process(self):
        api = engine()
        identity = [api['BOOT'], 424242, '1']
        with patch.dict(api, {'process_identity': lambda _: None}), patch.object(api['os'], 'kill', side_effect=ProcessLookupError):
            self.assertFalse(api['campaign_process_identity_live'](identity))
        with patch.dict(api, {'process_identity': lambda _: [api['BOOT'], 424242, '2']}):
            self.assertFalse(api['campaign_process_identity_live'](identity))

    def test_permission_error_does_not_prove_absence(self):
        api = engine()
        with patch.dict(api, {'process_identity': lambda _: None}), patch.object(api['os'], 'kill', side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError, 'uncertain'):
                api['campaign_process_identity_live']([api['BOOT'], 424242, '1'])

    def test_uncertain_supervisor_is_quarantined(self):
        api = engine()
        row = {'state': 'in_use', 'supervisor': [api['BOOT'], 424242, '1']}
        saved = []
        with patch.dict(api, {'process_identity': lambda _: None}), patch.object(api['os'], 'kill', side_effect=PermissionError):
            api['campaign_quarantine_interrupted_cleanup'](row, lambda value: saved.append(value.copy()))
        self.assertEqual(row['state'], 'quarantined')
        self.assertEqual(saved[-1]['state'], 'quarantined')

    def test_guarded_harmless_child(self):
        import sys, time, uuid
        api = engine()
        runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
        child, watchdog = runner.launch_guarded(['/usr/bin/python3', '-c', 'pass'], {}, '/tmp', time.time()+5, lambda *_: None)
        self.assertEqual(runner.wait_guarded(child, watchdog, time.time()+5), (0, True))

    def test_guard_rejection_does_not_execute_child(self):
        import time, uuid
        api = engine()
        runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
        calls = []
        def reject(*_):
            calls.append(True)
            raise ValueError('refused')
        with self.assertRaisesRegex(ValueError, 'refused'):
            runner.launch_guarded(['/usr/bin/python3', '-c', 'raise SystemExit(99)'], {}, '/tmp', time.time()+5, reject)
        self.assertEqual(calls, [True])

    def test_expiry_terminates_descendants(self):
        import time, uuid
        api = engine()
        runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
        code = 'import os,time; os.fork(); time.sleep(30)'
        deadline = time.time() + 3
        child, watchdog = runner.launch_guarded(['/usr/bin/python3', '-c', code], {}, '/tmp', deadline, lambda *_: None)
        _, drained = runner.wait_guarded(child, watchdog, deadline)
        self.assertTrue(drained)

    def test_cancel_drains_child_and_descendant(self):
        import os, tempfile, time, uuid
        api = engine()
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'ready'
            code = ('import os,sys,time; os.fork(); '
                    'open(sys.argv[1],"a").write("ready\\n"); time.sleep(30)')
            runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
            deadline = time.time() + 8
            child, watchdog = runner.launch_guarded(['/usr/bin/python3', '-c', code, str(marker)], {}, directory, deadline, lambda *_: None)
            until = time.monotonic() + 3
            while (not marker.exists() or len(marker.read_text().splitlines()) < 2) and time.monotonic() < until:
                time.sleep(.02)
            self.assertEqual(len(marker.read_text().splitlines()), 2)
            runner.cancel()
            _, drained = runner.wait_guarded(child, watchdog, deadline)
            self.assertTrue(drained)

    def test_guard_rejection_never_runs_target(self):
        import tempfile, time, uuid
        api = engine()
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'started'
            runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
            def reject(*_): raise ValueError('refused')
            with self.assertRaisesRegex(ValueError, 'refused'):
                runner.launch_guarded(['/usr/bin/python3', '-c', 'import pathlib,sys; pathlib.Path(sys.argv[1]).touch()', str(marker)], {}, directory, time.time()+5, reject)
            self.assertFalse(marker.exists())

    def test_cancellation_does_not_signal_unrelated_child(self):
        import subprocess, time, uuid
        api = engine()
        unrelated = subprocess.Popen(['/usr/bin/python3', '-c', 'import time; time.sleep(20)'])
        try:
            runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
            deadline = time.time()+5
            child, watchdog = runner.launch_guarded(['/usr/bin/python3', '-c', 'import time; time.sleep(20)'], {}, '/tmp', deadline, lambda *_: None)
            runner.cancel()
            self.assertTrue(runner.wait_guarded(child, watchdog, deadline)[1])
            self.assertIsNone(unrelated.poll())
        finally:
            unrelated.terminate()
            unrelated.wait(timeout=3)

    def test_supervisor_loss_is_uncertain_not_drained(self):
        import os, signal, tempfile, time, uuid
        api = engine()
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'ready'
            runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
            deadline = time.time() + 5
            code = 'import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(1)'
            child, watchdog = runner.launch_guarded(['/usr/bin/python3', '-c', code, str(marker)], {}, directory, deadline, lambda *_: None)
            until = time.monotonic() + 2
            while not marker.exists() and time.monotonic() < until: time.sleep(.02)
            self.assertTrue(marker.exists())
            watchdog.kill()
            self.assertFalse(runner.wait_guarded(child, watchdog, deadline)[1])

    def test_background_child_is_stopped_and_marked_uncertain(self):
        import tempfile, time, uuid
        api = engine()
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'descendant'
            code = ('import os,sys,time; p=os.fork(); '
                    '(open(sys.argv[1],"w").write("ready"),time.sleep(20)) if p==0 '
                    'else time.sleep(.2)')
            runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
            deadline = time.time()+7
            child, watchdog = runner.launch_guarded(['/usr/bin/python3', '-c', code, str(marker)], {}, directory, deadline, lambda *_: None)
            start = time.monotonic()
            result, drained = runner.wait_guarded(child, watchdog, deadline)
            self.assertTrue(marker.exists())
            self.assertEqual(result, 0)
            self.assertFalse(drained)
            self.assertLess(time.monotonic()-start, 4)

    def test_cancelled_child_trapping_sigterm_cannot_report_success(self):
        import tempfile, time, uuid
        api = engine()
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'ready'
            code = ('import signal,sys,time,pathlib; '
                    'signal.signal(signal.SIGTERM,lambda *_:sys.exit(0)); '
                    'pathlib.Path(sys.argv[1]).touch(); time.sleep(20)')
            runner = api['CampaignProcessSupervisor'](uuid.uuid4().hex)
            deadline = time.time()+5
            child, watchdog = runner.launch_guarded(['/usr/bin/python3', '-c', code, str(marker)], {}, directory, deadline, lambda *_: None)
            until=time.monotonic()+2
            while not marker.exists() and time.monotonic()<until: time.sleep(.02)
            self.assertTrue(marker.exists())
            runner.cancel()
            result, drained=runner.wait_guarded(child, watchdog, deadline)
            self.assertNotEqual(result, 0)
            self.assertTrue(drained)

    def test_foreground_process_group_signal_cancels_and_drains(self):
        import os, signal, subprocess, sys, tempfile, time
        harness = '''
import json,pathlib,sys,time,uuid
sys.path.insert(0,sys.argv[1]); from test_campaign_run import engine
api=engine(); runner=api['CampaignProcessSupervisor'](uuid.uuid4().hex)
child_code="import pathlib,signal,sys,time; signal.signal(signal.SIGTERM,lambda *_:sys.exit(0)); pathlib.Path(sys.argv[1]).touch(); time.sleep(20)"
deadline=time.time()+8
child,worker=runner.launch_guarded(['/usr/bin/python3','-c',child_code,sys.argv[2]],{},'/tmp',deadline,lambda *_:None)
result=runner.wait_guarded(child,worker,deadline)
pathlib.Path(sys.argv[3]).write_text(json.dumps(result))
'''
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(number=number), tempfile.TemporaryDirectory() as directory:
                marker = Path(directory) / 'ready'; result = Path(directory) / 'result'
                proc = subprocess.Popen([sys.executable, '-c', harness, str(SOURCE.parents[1] / 'tests'), str(marker), str(result)], start_new_session=True)
                try:
                    until=time.monotonic()+4
                    while not marker.exists() and time.monotonic()<until: time.sleep(.02)
                    self.assertTrue(marker.exists())
                    os.killpg(proc.pid, number)
                    self.assertEqual(proc.wait(timeout=5), 0)
                    exit_code, drained=json.loads(result.read_text())
                    self.assertNotEqual(exit_code, 0)
                    self.assertTrue(drained)
                finally:
                    if proc.poll() is None: proc.kill(); proc.wait(timeout=3)

    def test_parent_death_drains_child(self):
        import subprocess, sys, tempfile, time
        harness='''
import pathlib,sys,time,uuid
sys.path.insert(0,sys.argv[1]); from test_campaign_run import engine
runner=engine()['CampaignProcessSupervisor'](uuid.uuid4().hex)
code="import os,pathlib,signal,sys,time; signal.signal(signal.SIGTERM,lambda *_:(pathlib.Path(sys.argv[2]).touch(),sys.exit(0))); pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(20)"
deadline=time.time()+6
child,worker=runner.launch_guarded(['/usr/bin/python3','-c',code,sys.argv[2],sys.argv[3]],{},'/tmp',deadline,lambda *_:None)
runner.wait_guarded(child,worker,deadline)
'''
        with tempfile.TemporaryDirectory() as directory:
            ready=Path(directory)/'ready'; stopped=Path(directory)/'stopped'
            proc=subprocess.Popen([sys.executable,'-c',harness,str(SOURCE.parents[1]/'tests'),str(ready),str(stopped)],start_new_session=True)
            try:
                until=time.monotonic()+4
                while not ready.exists() and time.monotonic()<until: time.sleep(.02)
                self.assertTrue(ready.exists())
                proc.kill(); proc.wait(timeout=3)
                until=time.monotonic()+4
                while not stopped.exists() and time.monotonic()<until: time.sleep(.02)
                self.assertTrue(stopped.exists())
                pid=int(ready.read_text())
                until=time.monotonic()+3
                while time.monotonic()<until:
                    try:
                        state=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[0]
                    except FileNotFoundError:
                        break
                    if state == 'Z': break
                    time.sleep(.02)
                else:
                    self.fail('child remained live after parent death')
            finally:
                if proc.poll() is None: proc.kill(); proc.wait(timeout=3)

    def test_expired_child_trapping_sigterm_cannot_report_success(self):
        import tempfile, time, uuid
        api=engine()
        with tempfile.TemporaryDirectory() as directory:
            marker=Path(directory)/'ready'
            code=('import signal,sys,time,pathlib; signal.signal(signal.SIGTERM,lambda *_:sys.exit(0)); '
                  'pathlib.Path(sys.argv[1]).touch(); time.sleep(20)')
            runner=api['CampaignProcessSupervisor'](uuid.uuid4().hex)
            deadline=time.time()+2
            child,watchdog=runner.launch_guarded(['/usr/bin/python3','-c',code,str(marker)],{},directory,deadline,lambda *_:None)
            result,drained=runner.wait_guarded(child,watchdog,deadline)
            self.assertTrue(marker.exists())
            self.assertNotEqual(result,0)
            self.assertTrue(drained)
