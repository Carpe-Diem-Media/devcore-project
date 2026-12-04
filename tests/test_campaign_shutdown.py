import json
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / 'bin/devcore-project'


def engine():
    code = SOURCE.read_text().split('# DEVCORE_VERIFY_PYTHON_BEGIN\n')[1].split('\n# DEVCORE_VERIFY_PYTHON_END')[0]
    ns = {'__name__': 'shutdown_test'}
    exec(compile(code, str(SOURCE), 'exec'), ns)
    return ns


class ShutdownTests(unittest.TestCase):
    def setUp(self):
        self.api = engine()
        self.cid = 'a' * 64
        self.intent = {'container_id': self.cid}
        self.calls = []
        self.records = []
        self.clients = 0
        self.states = [self.state(), self.state(), self.state(False)]
        self.fail = None

    def state(self, running=True, **changes):
        obj = {'Id': self.cid, 'RestartCount': 0,
               'Config': {'Entrypoint': ['docker-entrypoint.sh'], 'Cmd': ['postgres']},
               'HostConfig': {'RestartPolicy': {'Name': 'no'}},
               'State': {'Running': running, 'Restarting': False, 'OOMKilled': False,
                         'StartedAt': '2026-01-01T00:00:00Z', 'FinishedAt': '0001-01-01T00:00:00Z' if running else '2026-01-01T00:01:00Z',
                         'ExitCode': 0, 'Error': '', 'Status': 'running' if running else 'exited'}}
        obj.update(changes)
        return obj

    def command(self, argv, input=None):
        self.calls.append((argv, input))
        if self.fail and self.fail in argv:
            raise TimeoutError('uncertain')
        if 'inspect' in argv:
            return json.dumps([self.states.pop(0) if len(self.states) > 1 else self.states[0]])
        if 'exec' in argv:
            self.assertIn('pg_stat_activity', input)
            self.assertIn('pg_backend_pid()', input)
            return str(self.clients)
        if 'kill' in argv:
            self.assertEqual(self.records, ['smart_shutdown_submitted'])
            return self.cid
        raise AssertionError(argv)

    def execute(self):
        return self.api['campaign_smart_shutdown'](self.command, self.intent, self.cid, self.records.append,
                                                   max_polls=2, sleep=lambda _: None)

    def assert_no_escalation(self):
        self.assertFalse(any(any(x in argv for x in ('rm', 'stop', 'SIGKILL', '-f')) for argv, _ in self.calls))

    def test_clean_stop(self):
        self.execute()
        signals = [a for a, _ in self.calls if 'kill' in a]
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0][-3:], ['--signal', 'SIGTERM', self.cid])
        self.assert_no_escalation()

    def test_active_client_blocks_signal(self):
        self.clients = 1
        with self.assertRaises(ValueError): self.execute()
        self.assertFalse(self.records)
        self.assertFalse(any('kill' in a for a, _ in self.calls))

    def test_failure_never_escalates(self):
        self.fail = 'kill'
        with self.assertRaises(TimeoutError): self.execute()
        self.assertEqual(self.records, ['smart_shutdown_submitted'])
        self.assert_no_escalation()

    def test_restart_or_oom_rejected(self):
        for field, value in [('RestartCount', 1), ('Id', 'b' * 64)]:
            with self.subTest(field=field):
                self.setUp()
                self.states = [self.state(), self.state(), self.state(False, **{field: value})]
                with self.assertRaises(ValueError): self.execute()
                self.assert_no_escalation()
        self.setUp()
        stopped = self.state(False)
        stopped['State']['OOMKilled'] = True
        self.states = [self.state(), self.state(), stopped]
        with self.assertRaises(ValueError): self.execute()

    def test_unexpected_entrypoint_is_rejected_before_signal(self):
        self.states[0]['Config']['Entrypoint'] = ['/bin/sh']
        with self.assertRaises(ValueError): self.execute()
        self.assertFalse(any('kill' in a for a, _ in self.calls))

    def test_timeout_never_escalates(self):
        self.states = [self.state()]
        with self.assertRaises(TimeoutError): self.execute()
        self.assert_no_escalation()

    def test_mismatched_checked_id_and_record_failure_prevent_signal(self):
        with self.assertRaises(ValueError):
            self.api['campaign_smart_shutdown'](self.command, self.intent, 'b' * 64, self.records.append)
        self.assertFalse(self.calls)
        def fail_record(_): raise OSError('disk')
        with self.assertRaises(OSError):
            self.api['campaign_smart_shutdown'](self.command, self.intent, self.cid, fail_record)
        self.assertFalse(any('kill' in a for a, _ in self.calls))


if __name__ == '__main__': unittest.main()
