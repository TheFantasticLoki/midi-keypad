"""Tests for the shell scripts in tools/."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import TOOLS  # noqa: E402
from test_osu_compare import phone_rows  # noqa: E402

BASH = shutil.which("bash")


def run(*args, **kwargs):
    return subprocess.run(list(args), capture_output=True, text=True, **kwargs)


@unittest.skipUnless(BASH, "bash not found")
class ReleaseVersion(unittest.TestCase):
    def version(self, tag):
        r = run(BASH, os.path.join(TOOLS, "release-version.sh"), tag)
        if r.returncode:
            return None
        return dict(line.split("=", 1) for line in r.stdout.split())

    def test_versions(self):
        cases = {
            "v1.2.3": ("1.2.3", "10203", "false"),
            "v1.2": ("1.2", "10200", "false"),
            "v2.0-beta.1": ("2.0-beta.1", "20000", "true"),
            "v0.1.0": ("0.1.0", "100", "false"),
            "v2.0.0-beta.1": ("2.0.0-beta.1", "20000", "true"),
            "v10.99.99": ("10.99.99", "109999", "false"),
            "v1.0.0-rc-2": ("1.0.0-rc-2", "10000", "true"),
        }
        for tag, (name, code, pre) in cases.items():
            self.assertEqual(self.version(tag), dict(name=name, code=code, prerelease=pre), tag)

    def test_rejected_tags(self):
        for tag in ("1.2.3", "v1", "v1.", "v1.2.", "v1.2.3.4", "vfoo", "v1.100.0", "v1.2.100", "v0.0.0",
                    "v01.2.3", "v1.02.3", "v1.2.03", "v0.0", "v-1.2.3", "v1.2.3 ", ""):
            self.assertIsNone(self.version(tag), repr(tag))

    def test_codes_increase_with_versions(self):
        tags = ["v0.0.1", "v0.1.0", "v0.99.99", "v1.0.0", "v1.0.1", "v1.2", "v1.2.1", "v1.10.0", "v2.0.0"]
        codes = [int(self.version(t)["code"]) for t in tags]
        self.assertEqual(codes, sorted(codes))
        self.assertEqual(len(set(codes)), len(codes))

    def test_workflow_uses_the_script(self):
        with open(os.path.join(TOOLS, "..", ".github", "workflows", "release.yml")) as f:
            self.assertIn("tools/release-version.sh", f.read())


@unittest.skipUnless(BASH and shutil.which("javac") and shutil.which("java"),
                     "bash and a JDK are needed")
class Replay(unittest.TestCase):
    def test_replays_a_given_log(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "taps-20261225-000000.csv")
            with open(log, "w") as f:
                f.write(phone_rows([(0, 60, "", 0.25, 0), (200, 61, "", 0.75, 0),
                                    (400, -1, "deadzone", 0.5, 0)]).replace(
                    "# device=Test", "# mode=0\n# device=Test"))
            r = run(BASH, os.path.join(TOOLS, "replay.sh"), log, "customDeadzonePercent=6")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("agreement with phone", r.stdout)
        self.assertIn("overrides {customDeadzonePercent=6}", r.stdout)

    def test_missing_log_lists_what_exists(self):
        r = run(BASH, os.path.join(TOOLS, "replay.sh"), "taplogs/taps-XXXX.csv")
        self.assertEqual(r.returncode, 1)
        self.assertIn("No such log", r.stderr)


if __name__ == "__main__":
    unittest.main()
