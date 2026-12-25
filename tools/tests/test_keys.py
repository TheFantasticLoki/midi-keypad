"""Tests for tools/keys.py. They never touch the real keyring or your key folder: keys go to
a temporary folder and passwords to an in-memory store, unless MIDI_KEYPAD_TEST_KEYRING=1
is set, which also runs one round trip through the real system keyring."""
import base64
import json
import os
import sys
import stat
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import load_tool, make_keystore, read, requires_keytool, run_cli

keys = load_tool("keys")


class FakeStore:
    name = "fake"
    values = {}

    @staticmethod
    def available():
        return True

    @classmethod
    def get(cls, name):
        return cls.values.get(name)

    @classmethod
    def set(cls, name, value):
        cls.values[name] = value

    @classmethod
    def delete(cls, name):
        cls.values.pop(name, None)


class KeysTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.keys_dir = os.path.join(self.tmp.name, "keys")
        self.local_properties = os.path.join(self.tmp.name, "local.properties")
        FakeStore.values = {}
        patches = [
            mock.patch.dict(os.environ, {"MIDI_KEYPAD_KEYS_DIR": self.keys_dir}),
            mock.patch.object(keys, "LOCAL_PROPERTIES", self.local_properties),
            mock.patch.dict(keys.STORES, {"fake": FakeStore}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for var in [v for v in os.environ if v.startswith("MIDI_KEYPAD_KEY_SECRET_")]:
            self.addCleanup(os.environ.__setitem__, var, os.environ.pop(var))

    def tearDown(self):
        self.tmp.cleanup()

    def keys(self, *args, **kwargs):
        return run_cli(keys, *args, **kwargs)

    def create(self, name="dev"):
        code, out, err = self.keys("create", name, "--store", "fake", "--keysize", "2048")
        self.assertEqual(code, 0, err)
        return out

    def props(self):
        return read(self.local_properties)


class NamesAndPaths(KeysTestCase):
    def test_rejects_unsafe_key_names(self):
        for bad in ("../evil", "a b", "", "-x", "k/ey"):
            code, _, err = self.keys("create", bad, "--store", "fake")
            self.assertNotEqual(code, 0, bad)

    def test_keys_dir_follows_environment(self):
        self.assertEqual(keys.keys_dir(), self.keys_dir)

    def test_env_var_names_are_shell_safe(self):
        self.assertEqual(keys.env_var("my-key.v2"), "MIDI_KEYPAD_KEY_SECRET_MY_KEY_V2")

    def test_unknown_key_error_lists_known_keys(self):
        with self.assertRaises(keys.KeyError_) as e:
            keys.load_key("nope")
        self.assertIn("none yet", str(e.exception))


@requires_keytool
class Create(KeysTestCase):
    def test_creates_keystore_metadata_and_stored_password(self):
        out = self.create("dev")
        keystore, meta_path = keys.key_paths("dev")
        self.assertTrue(os.path.exists(keystore))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(keystore).st_mode), 0o600)
        meta = json.loads(read(meta_path))
        self.assertEqual(meta["alias"], "midi-keypad")
        self.assertEqual(meta["store"], "fake")
        self.assertRegex(meta["sha256"], r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
        self.assertIn(meta["sha256"], out)
        secret = json.loads(FakeStore.values["dev"])
        self.assertEqual(secret["storePassword"], secret["keyPassword"])
        self.assertGreaterEqual(len(secret["storePassword"]), 24)
        # The stored password really opens the keystore.
        alias, fingerprint, _ = keys.inspect_keystore(keystore, secret["storePassword"])
        self.assertEqual((alias, fingerprint), ("midi-keypad", meta["sha256"]))

    def test_refuses_to_overwrite_an_existing_key(self):
        self.create("dev")
        before = read(keys.key_paths("dev")[0], "rb")
        code, _, err = self.keys("create", "dev", "--store", "fake")
        self.assertNotEqual(code, 0)
        self.assertIn("already exists", err)
        self.assertEqual(read(keys.key_paths("dev")[0], "rb"), before)

    def test_unavailable_store_is_an_error(self):
        with mock.patch.object(FakeStore, "available", staticmethod(lambda: False)):
            code, _, err = self.keys("create", "dev", "--store", "fake")
        self.assertNotEqual(code, 0)
        self.assertIn("isn't available", err)


@requires_keytool
class Selection(KeysTestCase):
    def test_use_keeps_other_local_properties(self):
        self.create("dev")
        with open(self.local_properties, "w") as f:
            f.write("sdk.dir=/opt/android\n")
        self.assertEqual(self.keys("use", "dev", "--for", "both")[0], 0)
        self.assertEqual(self.props(),
                         "sdk.dir=/opt/android\nsigning.debug=dev\nsigning.release=dev\n")
        self.assertEqual(keys.read_selection(), {"debug": "dev", "release": "dev"})
        self.keys("use", "--clear", "--for", "debug")
        self.assertEqual(self.props(), "sdk.dir=/opt/android\nsigning.release=dev\n")

    def test_use_replaces_rather_than_duplicates(self):
        self.create("dev")
        self.create("other")
        self.keys("use", "dev")
        self.keys("use", "other")
        self.assertEqual(self.props().count("signing.release"), 1)
        self.assertEqual(keys.read_selection()["release"], "other")

    def test_use_unknown_key_fails_and_changes_nothing(self):
        code, _, _ = self.keys("use", "ghost")
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(self.local_properties))

    def test_list_marks_the_selected_key(self):
        self.create("dev")
        self.keys("use", "dev", "--for", "release")
        code, out, _ = self.keys("list")
        self.assertEqual(code, 0)
        self.assertIn("<- release builds", out)
        self.assertIn("this machine's Android debug key", out)


@requires_keytool
class GradleHelper(KeysTestCase):
    def test_prints_signing_details_as_json(self):
        self.create("dev")
        code, out, _ = self.keys("gradle", "dev")
        self.assertEqual(code, 0)
        details = json.loads(out)
        secret = json.loads(FakeStore.values["dev"])
        self.assertEqual(details, dict(storeFile=keys.key_paths("dev")[0],
                                       keyAlias="midi-keypad", **secret))

    def test_unknown_key_exits_2_with_message_on_stderr(self):
        code, out, err = self.keys("gradle", "ghost")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no key named 'ghost'", err)

    def test_unstored_password_explains_how_to_supply_it(self):
        self.create("dev")
        FakeStore.values.clear()
        code, _, err = self.keys("gradle", "dev")
        self.assertEqual(code, 2)
        self.assertIn("MIDI_KEYPAD_KEY_SECRET_DEV", err)

    def test_environment_secret_wins_plain_or_json(self):
        self.create("dev")
        with mock.patch.dict(os.environ, {"MIDI_KEYPAD_KEY_SECRET_DEV": "plain"}):
            details = json.loads(self.keys("gradle", "dev")[1])
        self.assertEqual((details["storePassword"], details["keyPassword"]), ("plain", "plain"))
        secret = json.dumps(dict(storePassword="a", keyPassword="b"))
        with mock.patch.dict(os.environ, {"MIDI_KEYPAD_KEY_SECRET_DEV": secret}):
            details = json.loads(self.keys("gradle", "dev")[1])
        self.assertEqual((details["storePassword"], details["keyPassword"]), ("a", "b"))


@requires_keytool
class Import(KeysTestCase):
    def setUp(self):
        super().setUp()
        self.source = os.path.join(self.tmp.name, "old.p12")

    def import_(self, *extra, password="oldpass"):
        with mock.patch.dict(os.environ, {"MK_IMPORT_PASSWORD": password}):
            return self.keys("import", "old", self.source, "--store", "fake", *extra)

    def test_copies_keystore_and_finds_the_only_alias(self):
        make_keystore(self.source, "oldpass", "upload")
        code, out, err = self.import_()
        self.assertEqual(code, 0, err)
        meta = keys.load_key("old")
        self.assertEqual(meta["alias"], "upload")
        self.assertEqual(read(meta["keystore"], "rb"), read(self.source, "rb"))
        self.assertTrue(os.path.exists(self.source), "the original must be left in place")
        self.assertEqual(json.loads(FakeStore.values["old"])["storePassword"], "oldpass")

    def test_several_keys_need_an_alias(self):
        make_keystore(self.source, "oldpass", "one", "two")
        code, _, err = self.import_()
        self.assertNotEqual(code, 0)
        self.assertIn("several keys", err)
        self.assertEqual(self.import_("--alias", "two")[0], 0)
        self.assertEqual(keys.load_key("old")["alias"], "two")

    def test_wrong_password_is_rejected(self):
        make_keystore(self.source, "oldpass", "upload")
        code, _, err = self.import_(password="nope")
        self.assertNotEqual(code, 0)
        self.assertIn("can't read", err)
        self.assertEqual(keys.all_keys(), [])

    def test_no_store_keeps_nothing_secret(self):
        make_keystore(self.source, "oldpass", "upload")
        with mock.patch.dict(os.environ, {"MK_IMPORT_PASSWORD": "oldpass"}):
            code, out, _ = self.keys("import", "old", self.source, "--store", "none")
        self.assertEqual(code, 0)
        self.assertIn("not stored", out)
        self.assertEqual(FakeStore.values, {})
        self.assertNotIn("oldpass", read(keys.key_paths("old")[1]))


@requires_keytool
class CiExportPasswordRemove(KeysTestCase):
    def test_ci_print_gives_the_four_workflow_secrets(self):
        self.create("release")
        code, out, _ = self.keys("ci", "release", "--print")
        self.assertEqual(code, 0)
        values = dict(line.split("=", 1) for line in out.splitlines())
        self.assertEqual(set(values), {"RELEASE_KEYSTORE_BASE64", "RELEASE_KEYSTORE_PASSWORD",
                                       "RELEASE_KEY_ALIAS", "RELEASE_KEY_PASSWORD"})
        self.assertEqual(base64.b64decode(values["RELEASE_KEYSTORE_BASE64"]),
                         read(keys.key_paths("release")[0], "rb"))
        self.assertEqual(values["RELEASE_KEYSTORE_PASSWORD"],
                         json.loads(FakeStore.values["release"])["storePassword"])
        self.assertEqual(values["RELEASE_KEY_ALIAS"], "midi-keypad")

    def test_ci_asks_before_setting_secrets(self):
        self.create("release")
        with mock.patch.object(keys.shutil, "which", lambda _: "/usr/bin/gh"), \
                mock.patch.object(keys.subprocess, "run") as run, \
                mock.patch("builtins.input", return_value="n"):
            code, _, err = self.keys("ci", "release", "--repo", "someone/fork")
        self.assertNotEqual(code, 0)
        self.assertIn("cancelled", err)
        self.assertFalse(any("secret" in c.args[0] for c in run.call_args_list))

    def test_github_remote_parsing(self):
        cases = {
            "https://github.com/TheOwner/midi-keypad.git": "TheOwner/midi-keypad",
            "https://github.com/TheOwner/midi-keypad": "TheOwner/midi-keypad",
            "https://user@github.com/TheOwner/midi-keypad.git\n": "TheOwner/midi-keypad",
            "git@github.com:TheOwner/midi.keypad.git": "TheOwner/midi.keypad",
            "ssh://git@github.com/TheOwner/midi-keypad.git": "TheOwner/midi-keypad",
            "https://gitlab.com/TheOwner/midi-keypad.git": None,
            "/local/path/repo": None,
        }
        for url, repo in cases.items():
            self.assertEqual(keys.parse_github_remote(url), repo, url)

    def test_ci_targets_origin_not_the_upstream_parent(self):
        self.create("release")
        real_run = keys.subprocess.run

        def fake_run(cmd, *a, **kw):
            if cmd[:2] == ["git", "-C"]:
                return real_run(["echo", "https://github.com/me/fork.git"], capture_output=True,
                                text=True)
            if cmd[:2] == ["gh", "repo"]:
                raise AssertionError("must not ask gh, which may answer with the parent repo")
            return mock.DEFAULT

        with mock.patch.object(keys.shutil, "which", lambda _: "/usr/bin/gh"), \
                mock.patch.object(keys.subprocess, "run", side_effect=fake_run) as run, \
                mock.patch("builtins.input", return_value="y") as ask:
            code, _, err = self.keys("ci", "release")
        self.assertEqual(code, 0, err)
        self.assertIn("me/fork (your 'origin' remote", ask.call_args.args[0])
        secret_calls = [c for c in run.call_args_list if c.args[0][:3] == ["gh", "secret", "set"]]
        self.assertEqual(len(secret_calls), 4)
        self.assertTrue(all("me/fork" in c.args[0] for c in secret_calls))

    def test_ci_sets_secrets_through_stdin_not_argv(self):
        self.create("release")
        password = json.loads(FakeStore.values["release"])["storePassword"]
        with mock.patch.object(keys.shutil, "which", lambda _: "/usr/bin/gh"), \
                mock.patch.object(keys.subprocess, "run") as run:
            code, _, err = self.keys("ci", "release", "--repo", "someone/fork", "--yes")
        self.assertEqual(code, 0, err)
        calls = [c for c in run.call_args_list if c.args[0][:3] == ["gh", "secret", "set"]]
        self.assertEqual(len(calls), 4)
        for c in calls:
            self.assertIn("someone/fork", c.args[0])
            self.assertNotIn(password, " ".join(c.args[0]))
        self.assertIn(password, [c.kwargs["input"] for c in calls])

    def test_password_shows_the_stored_password(self):
        self.create("dev")
        out = self.keys("password", "dev")[1].strip()
        self.assertEqual(out, json.loads(FakeStore.values["dev"])["storePassword"])

    def test_remove_forgets_but_keeps_the_keystore(self):
        self.create("dev")
        self.keys("use", "dev", "--for", "both")
        keystore = keys.key_paths("dev")[0]
        code, out, _ = self.keys("remove", "dev")
        self.assertEqual(code, 0)
        self.assertEqual(keys.all_keys(), [])
        self.assertEqual(FakeStore.values, {})
        self.assertEqual(keys.read_selection(), {})
        self.assertFalse(os.path.exists(keystore))
        kept = [f for f in os.listdir(self.keys_dir) if f.startswith("dev.p12.removed-")]
        self.assertEqual(len(kept), 1)

    def test_delete_file_needs_the_name_typed(self):
        self.create("dev")
        keystore = keys.key_paths("dev")[0]
        with mock.patch("builtins.input", return_value="yes"):
            code, _, _ = self.keys("remove", "dev", "--delete-file")
        self.assertNotEqual(code, 0)
        self.assertTrue(os.path.exists(keystore), "a wrong confirmation must keep the file")
        self.create("dev2")
        with mock.patch("builtins.input", return_value="dev2"):
            self.assertEqual(self.keys("remove", "dev2", "--delete-file")[0], 0)
        self.assertFalse(os.path.exists(keys.key_paths("dev2")[0]))


@unittest.skipUnless(os.environ.get("MIDI_KEYPAD_TEST_KEYRING") == "1",
                     "set MIDI_KEYPAD_TEST_KEYRING=1 to test the real system keyring")
class RealKeyring(unittest.TestCase):
    def test_round_trip(self):
        store = keys.pick_store("auto")
        self.assertIsNot(store, keys.NoStore, "no system keyring available")
        name = "midi-keypad-selftest"
        try:
            store.set(name, "s3cret")
            self.assertEqual(store.get(name), "s3cret")
        finally:
            store.delete(name)
        self.assertIsNone(store.get(name))


if __name__ == "__main__":
    unittest.main()
