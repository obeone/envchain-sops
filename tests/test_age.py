"""Integration tests with real SOPS and disposable post-quantum age keys."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "envchain_sops.py"


def tool_version(name):
    """Return the version a tool reports, without contacting the network.

    Parameters
    ----------
    name : str
        Executable looked up in ``PATH``.

    Returns
    -------
    tuple of int
        Major and minor version, or ``(0, 0)`` when the tool is missing or
        its version cannot be read.
    """
    executable = shutil.which(name)
    if not executable:
        return (0, 0)
    result = subprocess.run(
        [executable, "--version"], capture_output=True, text=True, timeout=30,
        env=dict(os.environ, SOPS_DISABLE_VERSION_CHECK="1"))
    match = re.search(r"(\d+)\.(\d+)", result.stdout)
    return (int(match[1]), int(match[2])) if match else (0, 0)


# SOPS embeds its own age library: 3.12 is the first release that reads
# age1pq1 recipients. age-keygen creates such keys by default since 1.4.
@unittest.skipIf(tool_version("sops") < (3, 12), "SOPS 3.12 or newer is required")
@unittest.skipIf(tool_version("age-keygen") < (1, 4), "age 1.4 or newer is required")
class PostQuantumAgeTests(unittest.TestCase):
    """Check profiles encrypted to the keys age 1.4 generates by default."""

    def setUp(self):
        """Create an isolated key file, creation rule and profile directory."""
        temp = tempfile.TemporaryDirectory(prefix="envchain-age-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.profiles = self.root / "profiles"
        self.profiles.mkdir(mode=0o700)
        self.keys = self.root / "keys.txt"
        # No inherited SOPS setting may select a personal key or recipient.
        self.env = {name: value for name, value in os.environ.items()
                    if not name.upper().startswith("SOPS_")}
        self.env.update(ENVCHAIN_DIR=str(self.profiles),
                        SOPS_AGE_KEY_FILE=str(self.keys),
                        SOPS_DISABLE_VERSION_CHECK="1")

    def generate_key(self, name, *options):
        """Generate a disposable identity and return its text and recipient."""
        path = self.root / name
        subprocess.run(["age-keygen", *options, "-o", str(path)], check=True,
                       capture_output=True, timeout=30)
        recipient = subprocess.run(["age-keygen", "-y", str(path)], check=True,
                                   capture_output=True, text=True, timeout=30)
        return path.read_text(encoding="utf-8"), recipient.stdout.strip()

    def use_recipient(self, recipient):
        """Make the creation rule encrypt new profiles to one recipient."""
        (self.root / ".sops.yaml").write_text(
            "creation_rules:\n  - age: " + recipient + "\n", encoding="utf-8")

    def run_cli(self, *arguments, data=None):
        """Run the standalone entry point and require it to succeed."""
        result = subprocess.run([sys.executable, str(SCRIPT), *arguments],
                                env=self.env, input=data, text=True,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def run_sops(self, *arguments):
        """Run SOPS from the profile directory and require it to succeed."""
        result = subprocess.run(["sops", *arguments], env=self.env,
                                cwd=self.profiles, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0)

    def recipients(self, profile):
        """Return the age recipients recorded in an encrypted profile."""
        text = (self.profiles / (profile + ".env")).read_text(encoding="utf-8")
        return re.findall(r"^sops_age__list_\d+__map_recipient=(\S+)$", text, re.M)

    def variables(self, profile, *names):
        """Return the values a child process receives from a profile."""
        code = "import json, os, sys; print(json.dumps([os.environ.get(n) for n in sys.argv[1:]]))"
        return json.loads(self.run_cli(profile, "--", sys.executable, "-c", code, *names))

    def test_default_age_key_supports_every_profile_operation(self):
        """Set, update, list, run and unset work with a post-quantum key only."""
        identity, recipient = self.generate_key("pq.txt")
        self.assertTrue(recipient.startswith("age1pq1"))
        self.keys.write_text(identity, encoding="utf-8")
        self.use_recipient(recipient)

        self.run_cli("--set", "demo", "PQ_FIRST", data="one\n")
        self.run_cli("--set", "demo", "PQ_SECOND", data="two\n")
        self.assertEqual(self.recipients("demo"), [recipient])
        self.assertEqual(self.run_cli("--list", "demo").split(),
                         ["PQ_FIRST", "PQ_SECOND"])
        self.assertEqual(self.variables("demo", "PQ_FIRST", "PQ_SECOND"), ["one", "two"])

        self.run_cli("--unset", "demo", "PQ_SECOND")
        self.assertEqual(self.variables("demo", "PQ_FIRST", "PQ_SECOND"), ["one", None])
        self.assertEqual(self.recipients("demo"), [recipient])

    def test_documented_migration_drops_the_legacy_recipient(self):
        """Following the README leaves a profile only the new key can read."""
        old_identity, old_recipient = self.generate_key("old.txt", "-pq=false")
        new_identity, new_recipient = self.generate_key("pq.txt")
        self.keys.write_text(old_identity, encoding="utf-8")
        self.use_recipient(old_recipient)
        self.run_cli("--set", "demo", "PQ_FIRST", data="one\n")

        self.keys.write_text(old_identity + new_identity, encoding="utf-8")
        self.use_recipient(new_recipient)
        # A changed rule alone must not be mistaken for a migration.
        self.run_cli("--set", "demo", "PQ_SECOND", data="two\n")
        self.assertEqual(self.recipients("demo"), [old_recipient])

        self.run_sops("updatekeys", "--yes", "demo.env")
        self.run_sops("rotate", "--in-place", "demo.env")
        self.assertEqual(self.recipients("demo"), [new_recipient])
        self.keys.write_text(new_identity, encoding="utf-8")
        self.assertEqual(self.variables("demo", "PQ_FIRST", "PQ_SECOND"), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
