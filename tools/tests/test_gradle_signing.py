"""Integration tests for the signing setup in app/build.gradle: they run real Gradle builds
and check the APK signatures. Slow (a few minutes), so they only run when
MIDI_KEYPAD_GRADLE_TESTS=1 (tools/test.sh --all, and CI).

Keys and passwords stay in a temporary folder; nothing touches the system keyring, your key
folder or local.properties. The last test builds a normal debug APK again, so the APK left
in app/build is signed with this machine's debug key as usual."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import REPO, jdk_tool, make_keystore  # noqa: E402

ENABLED = os.environ.get("MIDI_KEYPAD_GRADLE_TESTS") == "1"
GRADLEW = os.path.join(REPO, "gradlew.bat" if os.name == "nt" else "gradlew")
APK = {
    "debug": os.path.join(REPO, "app/build/outputs/apk/debug/app-debug.apk"),
    "release": os.path.join(REPO, "app/build/outputs/apk/release/app-release.apk"),
    "unsigned": os.path.join(REPO, "app/build/outputs/apk/release/app-release-unsigned.apk"),
}


def build_tool(name):
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not home:
        props = os.path.join(REPO, "local.properties")
        if os.path.exists(props):
            with open(props) as f:
                for line in f:
                    if line.startswith("sdk.dir="):
                        home = line.split("=", 1)[1].strip()
    found = sorted(glob.glob(os.path.join(home or "/nonexistent", "build-tools", "*", name)))
    return found[-1] if found else None


@unittest.skipUnless(ENABLED, "set MIDI_KEYPAD_GRADLE_TESTS=1 to run Gradle builds")
class GradleSigning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.apksigner = build_tool("apksigner")
        cls.aapt2 = build_tool("aapt2")
        if not (cls.apksigner and cls.aapt2 and jdk_tool("keytool")):
            raise unittest.SkipTest("needs the Android SDK build-tools and a JDK")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.keys_dir = os.path.join(cls.tmp.name, "keys")
        # A managed key with no stored password (supplied through the environment), and
        # a plain keystore for the CI path.
        source = os.path.join(cls.tmp.name, "source.p12")
        make_keystore(source, "testpass", "managed")
        env = dict(os.environ, MIDI_KEYPAD_KEYS_DIR=cls.keys_dir, MK_IMPORT_PASSWORD="testpass")
        subprocess.run([sys.executable, os.path.join(REPO, "tools", "keys.py"), "import",
                        "itest", source, "--store", "none"], env=env, check=True,
                       capture_output=True)
        cls.ci_keystore = os.path.join(cls.tmp.name, "ci.p12")
        make_keystore(cls.ci_keystore, "cipass", "ci")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def gradle(self, *args, env=None, check=True):
        full_env = dict(os.environ, MIDI_KEYPAD_KEYS_DIR=self.keys_dir)
        for var in ("RELEASE_KEYSTORE_PATH", "RELEASE_KEYSTORE_PASSWORD", "RELEASE_KEY_ALIAS",
                    "RELEASE_KEY_PASSWORD"):
            full_env.pop(var, None)
        full_env.update(env or {})
        # Empty values override any key this checkout selected in local.properties.
        selection = [f"-Psigning.{bt}=" for bt in ("debug", "release")
                     if not any(a.startswith(f"-Psigning.{bt}=") for a in args)]
        r = subprocess.run([GRADLEW, "-q", *args, *selection], cwd=REPO, env=full_env,
                           capture_output=True, text=True)
        if check:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def signer(self, apk):
        r = subprocess.run([self.apksigner, "verify", "--print-certs", apk],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        # The line's prefix varies between build-tools versions ("Signer #1 ...", or with
        # SDK ranges), so take what follows "certificate DN: ".
        match = re.search(r"certificate DN: (.+)$", r.stdout, re.M)
        self.assertIsNotNone(match, r.stdout)
        return match.group(1).strip()

    def badging(self, apk):
        return subprocess.run([self.aapt2, "dump", "badging", apk], capture_output=True,
                              text=True).stdout.splitlines()[0]

    def clean_release(self):
        for path in (APK["release"], APK["unsigned"]):
            if os.path.exists(path):
                os.remove(path)

    def test_1_release_without_a_key_is_unsigned(self):
        self.clean_release()
        self.gradle("assembleRelease")
        self.assertTrue(os.path.exists(APK["unsigned"]))
        self.assertFalse(os.path.exists(APK["release"]))

    def test_2_managed_key_signs_release_and_debug(self):
        secret = {"MIDI_KEYPAD_KEY_SECRET_ITEST": "testpass"}
        self.clean_release()
        self.gradle("assembleRelease", "assembleDebug", "-Psigning.release=itest",
                    "-Psigning.debug=itest", env=secret)
        self.assertEqual(self.signer(APK["release"]), "CN=managed")
        self.assertEqual(self.signer(APK["debug"]), "CN=managed")

    def test_3_missing_password_fails_with_the_fix(self):
        r = self.gradle("assembleRelease", "-Psigning.release=itest", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("MIDI_KEYPAD_KEY_SECRET_ITEST", r.stdout + r.stderr)

    def test_4_selected_key_is_ignored_by_tests_and_debug(self):
        # A broken release selection must not affect anything but release builds.
        self.gradle("testDebugUnitTest", "assembleDebug", "-Psigning.release=does-not-exist")
        r = self.gradle("assembleRelease", "-Psigning.release=does-not-exist", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no key named 'does-not-exist'", r.stdout + r.stderr)

    def test_5_ci_environment_wins_and_sets_the_version(self):
        self.clean_release()
        env = dict(RELEASE_KEYSTORE_PATH=self.ci_keystore, RELEASE_KEYSTORE_PASSWORD="cipass",
                   RELEASE_KEY_ALIAS="ci", RELEASE_KEY_PASSWORD="cipass",
                   MIDI_KEYPAD_KEY_SECRET_ITEST="testpass")
        self.gradle("assembleRelease", "-Psigning.release=itest", "-PversionName=9.8.7-test",
                    "-PversionCode=90807", env=env)
        self.assertEqual(self.signer(APK["release"]), "CN=ci")
        badging = self.badging(APK["release"])
        self.assertIn("versionCode='90807'", badging)
        self.assertIn("versionName='9.8.7-test'", badging)

    def test_6_default_debug_build_uses_the_android_debug_key(self):
        self.gradle("assembleDebug")
        self.assertIn("Android Debug", self.signer(APK["debug"]))
        self.clean_release()


if __name__ == "__main__":
    unittest.main()
