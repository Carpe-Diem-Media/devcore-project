import time
import unittest
import json
from unittest.mock import patch
from types import SimpleNamespace

from test_campaign import engine


class RunAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.api = engine()
        self.now = int(time.time())
        self.manifest = {'allocation_id': 'a' * 32, 'generation': 'b' * 32,
                         'expires_at': self.now + 600}
        self.row = {'manifest': self.manifest,
                    'manifest_sha256': self.api['campaign_manifest_digest'](self.manifest)}
        self.intent = {'version': 1, 'action': 'run',
                       'manifest_sha256': self.row['manifest_sha256'],
                       'allocation_id': self.manifest['allocation_id'],
                       'generation': self.manifest['generation'],
                       'argv': ['/usr/bin/true'], 'expires_at': self.now + 60}

    def test_run_intent_binds_manifest_command_and_deadline(self):
        self.api['campaign_validate_run_intent'](self.row, self.intent, self.now)
        for field, value in [('manifest_sha256', '0' * 64), ('allocation_id', '0' * 32),
                             ('generation', '0' * 32), ('action', 'create'),
                             ('argv', []), ('expires_at', self.now + 601)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.api['campaign_validate_run_intent'](self.row, {**self.intent, field: value}, self.now)
        self.assertNotEqual(self.api['campaign_run_intent_digest'](self.intent),
                            self.api['campaign_run_intent_digest']({**self.intent, 'argv': ['/usr/bin/false']}))

    def test_expired_and_unknown_fields_are_rejected(self):
        for intent in ({**self.intent, 'expires_at': self.now}, {**self.intent, 'extra': True},
                       {**self.intent, 'argv': ['/bin/true', 'bad\x0bargument']}):
            with self.assertRaises(ValueError):
                self.api['campaign_validate_run_intent'](self.row, intent, self.now)

    def test_intent_too_large_for_consumer_registry_is_rejected(self):
        for argument in ('x' * 65536, '雪' * 12000):
            with self.subTest(length=len(argument)), self.assertRaisesRegex(ValueError, 'registry'):
                self.api['campaign_validate_run_intent'](
                    self.row, {**self.intent, 'argv': ['/bin/true', argument]}, self.now)

    def test_run_approval_binds_exact_intent_and_github_host(self):
        url = 'https://github.com/Carpe-Diem-Media/devcore-project/issues/256#issuecomment-123'
        body = self.api['campaign_run_approval_text'](self.intent)
        reply = {'user': {'login': 'JCSchoeman96'}, 'html_url': url,
                 'issue_url': 'https://api.github.com/repos/Carpe-Diem-Media/devcore-project/issues/256',
                 'body': body}
        with patch.object(self.api['subprocess'], 'run', return_value=SimpleNamespace(returncode=0, stdout=json.dumps(reply))) as run:
            self.api['campaign_run_owner_approval'](self.intent, url)
            self.assertEqual(run.call_args.args[0][:4], ['gh', 'api', '--hostname', 'github.com'])
            with self.assertRaises(ValueError):
                self.api['campaign_run_owner_approval']({**self.intent, 'argv': ['/usr/bin/false']}, url)
