from copy import deepcopy
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "bin/devcore-project"


def engine():
    code = SOURCE.read_text().split("# DEVCORE_VERIFY_PYTHON_BEGIN\n")[1]
    code = code.split("\n# DEVCORE_VERIFY_PYTHON_END")[0]
    namespace = {"__name__": "verify_test"}
    exec(compile(code, str(SOURCE), "exec"), namespace)
    return namespace


def identity():
    allocation = "a" * 32
    return {
        "allocation_id": allocation,
        "generation": "f" * 32,
        "admin_file": "/private/campaign/admin-password",
        "container_id": "b" * 64,
        "image_id": "sha256:" + "c" * 64,
        "volume_name": "devcore-campaign-" + allocation,
        "port": 55438,
        "source": "d" * 40,
        "authorization_id": "approval-1",
        "expected_owner": "devcore_campaign_admin",
        "database": "new_you_campaign",
        "runtime_role": "new_you_campaign_app",
        "marker": "newyou-campaign:" + allocation,
        "expires_at": 2000,
    }


def inspection(row):
    label = {"io.devcore.campaign.allocation": row["allocation_id"],
             "io.devcore.campaign.generation": row["generation"]}
    return ({
        "Id": row["container_id"],
        "Image": row["image_id"],
        "Config": {"Labels": label.copy()},
        "Mounts": [{"Type": "volume", "Name": row["volume_name"],
                    "Destination": "/var/lib/postgresql"},
                   {"Type": "bind", "Source": row["admin_file"],
                    "Destination": "/run/admin-password", "RW": False}],
        "NetworkSettings": {"Ports": {"5432/tcp": [
            {"HostIp": "127.0.0.1", "HostPort": str(row["port"])}]}},
    }, {"Name": row["volume_name"], "Labels": label.copy()})


class CampaignLifecycleTests(unittest.TestCase):
    def test_retained_allocation_can_be_reused(self):
        transition = engine()["campaign_transition"]
        row = {**identity(), "state": "requested"}
        for state in ("authorized", "preparing", "ready", "in_use", "retained", "in_use"):
            transition(row, state)
            self.assertEqual(row["state"], state)

    def test_cleanup_needs_explicit_authorization(self):
        transition = engine()["campaign_transition"]
        row = {**identity(), "state": "retained"}
        with self.assertRaises(ValueError):
            transition(row, "cleanup_requested")
        self.assertEqual(row["state"], "retained")
        transition(row, "cleanup_requested", authorization=True)
        transition(row, "released", authorization=True)
        self.assertEqual(row["state"], "released")

    def test_quarantined_allocation_cannot_resume_automatically(self):
        transition = engine()["campaign_transition"]
        for target in ("ready", "in_use", "retained", "cleanup_requested", "released"):
            row = {**identity(), "state": "quarantined"}
            with self.subTest(target=target), self.assertRaises(ValueError):
                transition(row, target)
            self.assertEqual(row["state"], "quarantined")

    def test_invalid_transition_does_not_change_state(self):
        row = {**identity(), "state": "requested"}
        with self.assertRaises(ValueError):
            engine()["campaign_transition"](row, "in_use")
        self.assertEqual(row["state"], "requested")


class CampaignOwnershipTests(unittest.TestCase):
    def test_exact_owned_container_and_volume_are_accepted(self):
        row = identity()
        info, volume = inspection(row)
        engine()["campaign_verify_ownership"](info, volume, row)

    def test_identity_mismatch_rejects_container_or_volume(self):
        row = identity()
        info, volume = inspection(row)
        mutations = [
            ("container ID", lambda i, v: i.update(Id="e" * 64)),
            ("image ID", lambda i, v: i.update(Image="sha256:" + "e" * 64)),
            ("container label", lambda i, v: i["Config"]["Labels"].update({"io.devcore.campaign.allocation": "e" * 32})),
            ("volume label", lambda i, v: v["Labels"].update({"io.devcore.campaign.allocation": "e" * 32})),
            ("container generation", lambda i, v: i["Config"]["Labels"].update({"io.devcore.campaign.generation": "e" * 32})),
            ("volume generation", lambda i, v: v["Labels"].update({"io.devcore.campaign.generation": "e" * 32})),
            ("missing container generation", lambda i, v: i["Config"]["Labels"].pop("io.devcore.campaign.generation")),
            ("missing volume generation", lambda i, v: v["Labels"].pop("io.devcore.campaign.generation")),
            ("admin source", lambda i, v: i["Mounts"][1].update(Source="/private/campaign/other")),
            ("admin destination", lambda i, v: i["Mounts"][1].update(Destination="/elsewhere")),
            ("admin writable", lambda i, v: i["Mounts"][1].update(RW=True)),
            ("admin missing RW", lambda i, v: i["Mounts"][1].pop("RW")),
            ("missing admin mount", lambda i, v: i["Mounts"].pop()),
            ("volume name", lambda i, v: v.update(Name="foreign")),
            ("mount name", lambda i, v: i["Mounts"][0].update(Name="foreign")),
            ("mount type", lambda i, v: i["Mounts"][0].update(Type="bind")),
            ("mount destination", lambda i, v: i["Mounts"][0].update(Destination="/elsewhere")),
            ("host address", lambda i, v: i["NetworkSettings"]["Ports"]["5432/tcp"][0].update(HostIp="0.0.0.0")),
            ("host port", lambda i, v: i["NetworkSettings"]["Ports"]["5432/tcp"][0].update(HostPort="55439")),
            ("additional binding", lambda i, v: i["NetworkSettings"]["Ports"]["5432/tcp"].append({"HostIp": "0.0.0.0", "HostPort": "55438"})),
            ("additional volume", lambda i, v: i["Mounts"].append({"Type": "volume", "Name": "foreign", "Destination": "/data"})),
            ("additional bind mount", lambda i, v: i["Mounts"].append({"Type": "bind", "Source": "/tmp/foreign", "Destination": "/data"})),
            ("additional published port", lambda i, v: i["NetworkSettings"]["Ports"].update({"9999/tcp": [{"HostIp": "0.0.0.0", "HostPort": "9999"}]})),
            ("missing container labels", lambda i, v: i["Config"].update(Labels=None)),
            ("missing volume labels", lambda i, v: v.update(Labels=None)),
        ]
        verify = engine()["campaign_verify_ownership"]
        for name, mutate in mutations:
            candidate_info, candidate_volume = deepcopy(info), deepcopy(volume)
            mutate(candidate_info, candidate_volume)
            with self.subTest(name=name), self.assertRaises(ValueError):
                verify(candidate_info, candidate_volume, row)


class CampaignManifestTests(unittest.TestCase):
    def test_unexpired_manifest_with_exact_identities_is_accepted(self):
        engine()["campaign_check_manifest"](identity(), 1000)

    def test_expired_manifest_is_rejected(self):
        check = engine()["campaign_check_manifest"]
        for now in (2000, 2001):
            with self.subTest(now=now), self.assertRaises(ValueError):
                check(identity(), now)

    def test_missing_or_malformed_identity_is_rejected(self):
        check = engine()["campaign_check_manifest"]
        bad_values = {
            "allocation_id": "A" * 32,
            "generation": "bad",
            "admin_file": "relative",
            "container_id": "short",
            "image_id": "latest",
            "volume_name": "foreign",
            "port": 55439,
            "source": "not-a-sha",
            "authorization_id": "",
            "expected_owner": "postgres",
            "database": "other_database",
            "runtime_role": "postgres",
            "marker": "newyou-campaign:" + "e" * 32,
            "expires_at": "tomorrow",
        }
        for key, value in bad_values.items():
            with self.subTest(key=key, problem="missing"), self.assertRaises(ValueError):
                manifest = identity()
                del manifest[key]
                check(manifest, 1000)
            with self.subTest(key=key, problem="malformed"), self.assertRaises(ValueError):
                check({**identity(), key: value}, 1000)


class CampaignDatabaseTests(unittest.TestCase):
    def observation(self, manifest):
        return {
            "database": manifest["database"],
            "current_user": manifest["runtime_role"],
            "session_user": manifest["runtime_role"],
            "owner": manifest["expected_owner"],
            "marker": manifest["marker"],
            "server_version_num": 180006,
            "role_flags": {"rolcanlogin": True, "rolsuper": False,
                           "rolcreatedb": False, "rolcreaterole": False,
                           "rolreplication": False, "rolbypassrls": False},
            "memberships": [],
        }

    def test_exact_database_identity_and_restricted_role_are_accepted(self):
        manifest = identity()
        engine()["campaign_verify_database"](self.observation(manifest), manifest)

    def test_each_database_identity_mismatch_is_rejected(self):
        manifest = identity()
        verify = engine()["campaign_verify_database"]
        for key, value in (("database", "other"), ("current_user", "postgres"),
                           ("session_user", "postgres"), ("owner", "postgres"),
                           ("marker", "other"), ("server_version_num", 180005),
                           ("memberships", ["other_role"])):
            observation = self.observation(manifest)
            observation[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify(observation, manifest)

    def test_each_privileged_role_flag_is_rejected(self):
        manifest = identity()
        verify = engine()["campaign_verify_database"]
        for key in self.observation(manifest)["role_flags"]:
            observation = self.observation(manifest)
            observation["role_flags"][key] = not observation["role_flags"][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify(observation, manifest)

    def test_numeric_role_flags_are_not_boolean_evidence(self):
        manifest = identity()
        observation = self.observation(manifest)
        observation["role_flags"]["rolcanlogin"] = 1
        with self.assertRaises(ValueError):
            engine()["campaign_verify_database"](observation, manifest)

    def test_missing_observation_or_flag_fails_closed(self):
        manifest = identity()
        verify = engine()["campaign_verify_database"]
        for key in self.observation(manifest):
            observation = self.observation(manifest)
            del observation[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify(observation, manifest)
        for key in self.observation(manifest)["role_flags"]:
            observation = self.observation(manifest)
            del observation["role_flags"][key]
            with self.subTest(flag=key), self.assertRaises(ValueError):
                verify(observation, manifest)


if __name__ == "__main__":
    unittest.main()
