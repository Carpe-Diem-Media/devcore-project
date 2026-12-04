import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_campaign import engine


REFERENCE = "https://github.com/Carpe-Diem-Media/devcore-project/issues/256#issuecomment-123"


def proposal(api):
    allocation, generation = "a" * 32, "b" * 32
    state = Path(api["pwd"].getpwuid(os.getuid()).pw_dir).resolve() / ".local/state/devcore-verification-v1"
    secret = state / ("campaign-secrets-" + allocation)
    return {"version": 1, "allocation_id": allocation, "generation": generation,
            "issued_at": 1000, "expires_at": 2000, "devcore_source": "c" * 40,
            "project_source": "d" * 40, "project_tree": "f" * 40,
            "project_root": str(Path.cwd().resolve()), "devcore_root": str(Path.cwd().resolve()),
            "executable_sha256": "1" * 64,
            "image_id": "sha256:" + "e" * 64,
            "container_name": "devcore-campaign-" + generation,
            "volume_name": "devcore-campaign-" + allocation, "port": 55438,
            "admin_file": str(secret / "admin-password"), "app_file": str(secret / "app-password"),
            "expected_owner": "devcore_campaign_admin", "database": "new_you_campaign",
            "runtime_role": "new_you_campaign_app", "marker": "newyou-campaign:" + allocation}


def response(api, manifest):
    return {"user": {"login": "JCSchoeman96"}, "html_url": REFERENCE,
            "issue_url": "https://api.github.com/repos/Carpe-Diem-Media/devcore-project/issues/256",
            "body": api["campaign_approval_text"](manifest)}


class CampaignProposalTests(unittest.TestCase):
    def test_manifest_digest_uses_utf8_for_non_ascii_paths(self):
        import hashlib
        api = engine()
        expected = hashlib.sha256('{"path":"café"}'.encode('utf-8')).hexdigest()
        self.assertEqual(api['campaign_manifest_digest']({'path': 'café'}), expected)
        vector = {'project_root': '/tmp/é/雪/😀', 'generation': 'synthetic',
                  'argv': ['/tmp/misé', 'ecto.migrate']}
        self.assertEqual(api['campaign_manifest_digest'](vector),
                         '02e3edbed655fc02e57a494e61ee61e8f3c058c7a757c51e241f07b548267b7c')

    def test_valid_proposal_and_exact_approval_text(self):
        api = engine()
        manifest = proposal(api)
        api["campaign_validate_proposal"](manifest, 1500)
        self.assertEqual(api["campaign_approval_text"](manifest),
                         "DEVCORE_CAMPAIGN_APPROVAL_V1\naction: create\nmanifest-sha256: " +
                         api["campaign_manifest_digest"](manifest))

    def test_rejects_expired_or_not_yet_valid_proposal(self):
        api = engine()
        for now in (999, 2000):
            with self.subTest(now=now), self.assertRaises(ValueError):
                api["campaign_validate_proposal"](proposal(api), now)

    def test_allocation_and_generation_are_distinct(self):
        api = engine()
        manifest = proposal(api)
        manifest['generation'] = manifest['allocation_id']
        manifest['container_name'] = 'devcore-campaign-' + manifest['generation']
        with self.assertRaises(ValueError):
            api['campaign_validate_proposal'](manifest, 1500)

    def test_control_characters_in_paths_are_rejected(self):
        api = engine()
        with self.assertRaises(ValueError):
            api['campaign_validate_proposal']({**proposal(api), 'project_root': '/tmp/unsafe\x0bpath'}, 1500)

    def test_rejects_missing_extra_and_invalid_fields(self):
        api = engine()
        good = proposal(api)
        for key in good:
            candidate = good.copy()
            del candidate[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                api["campaign_validate_proposal"](candidate, 1500)
        for key, value in (("devcore_source", "wrong"), ("project_source", "wrong"),
                           ("image_id", "latest"), ("generation", "wrong"), ("port", 55439),
                           ("project_tree", "wrong"), ("project_root", "relative"), ("devcore_root", "relative"),
                           ("executable_sha256", "wrong"),
                           ("extra", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                api["campaign_validate_proposal"]({**good, key: value}, 1500)

    def test_private_manifest_rejects_duplicate_fields(self):
        api = engine()
        with TemporaryDirectory() as root:
            path = Path(root) / "manifest.json"
            path.write_text('{"generation":"first", "generation":"second"}')
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                api["campaign_private_read"](path)


class CampaignApprovalTests(unittest.TestCase):
    def test_approval_is_bound_to_exact_author_url_issue_and_text(self):
        api = engine()
        manifest = proposal(api)
        data = response(api, manifest)
        run = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(data)))
        with patch.object(api["subprocess"], "run", run):
            receipt = api["campaign_owner_approval"](manifest, REFERENCE)
        self.assertEqual((receipt["author"], receipt["url"]), ("JCSchoeman96", REFERENCE))
        self.assertEqual(run.call_args.args[0], ["gh", "api", "--hostname", "github.com", "repos/Carpe-Diem-Media/devcore-project/issues/comments/123"])

    def test_rejects_changed_response_fields_or_digest(self):
        api = engine()
        manifest = proposal(api)
        for key, value in (("user", {"login": "someone-else"}), ("html_url", REFERENCE + "0"),
                           ("issue_url", "https://api.github.com/repos/Carpe-Diem-Media/devcore-project/issues/257"),
                           ("body", "DEVCORE_CAMPAIGN_APPROVAL_V1\naction: create\nmanifest-sha256: " + "0" * 64)):
            data = response(api, manifest)
            data[key] = value
            run = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(data)))
            with self.subTest(key=key), patch.object(api["subprocess"], "run", run), self.assertRaises(ValueError):
                api["campaign_owner_approval"](manifest, REFERENCE)

    def test_approval_does_not_cover_changed_source_image_generation_or_port(self):
        api = engine()
        original = proposal(api)
        data = response(api, original)
        for key, value in (("devcore_source", "1" * 40), ("project_source", "2" * 40),
                           ("image_id", "sha256:" + "3" * 64), ("generation", "4" * 32),
                           ("port", 55439)):
            run = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(data)))
            with self.subTest(key=key), patch.object(api["subprocess"], "run", run), self.assertRaises(ValueError):
                api["campaign_owner_approval"]({**original, key: value}, REFERENCE)

    def test_invalid_reference_and_failed_gh_are_rejected(self):
        api = engine()
        run = Mock(return_value=SimpleNamespace(returncode=1, stdout=""))
        with patch.object(api["subprocess"], "run", run):
            with self.assertRaises(ValueError):
                api["campaign_owner_approval"](proposal(api), "https://github.com/other/repo/issues/256#issuecomment-123")
            run.assert_not_called()
            with self.assertRaises(ValueError):
                api["campaign_owner_approval"](proposal(api), REFERENCE)

    def test_unapproved_operations_do_not_invoke_external_commands(self):
        api = engine()
        with patch.object(api["subprocess"], "run") as run:
            for action in ("provision", "cleanup"):
                with self.subTest(action=action), self.assertRaises(ValueError):
                    api["campaign_main"]([action])
            with self.assertRaises(SystemExit):
                api["campaign_main"](["run"])
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
