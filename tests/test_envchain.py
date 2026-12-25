"""Portable integration tests with real SOPS and disposable GPG recipients."""

import contextlib
import io
import json
from importlib import metadata
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "envchain_sops.py"


class EnvchainTests(unittest.TestCase):
    """Check the public CLI without consulting personal profiles or keys."""

    @classmethod
    def setUpClass(cls):
        """Generate an isolated recipient and seed encrypted test profiles."""
        cls.temp = tempfile.TemporaryDirectory(prefix="envchain-test-")
        cls.root = Path(cls.temp.name)
        cls.home = cls.root / "gnupg"
        cls.home.mkdir(mode=0o700)
        cls.profiles = cls.root / "profiles with spaces"
        cls.profiles.mkdir()
        gpg = shutil.which("gpg")
        if not gpg or not shutil.which("sops"):
            raise RuntimeError("Integration tests require gpg and SOPS >= 3.11 in PATH")
        cls.gpg = gpg
        cls.env = dict(os.environ, GNUPGHOME=cls.gnupg_home(gpg, cls.home),
                       ENVCHAIN_DIR=str(cls.profiles), SOPS_DISABLE_VERSION_CHECK="1")
        for name in ("SOPS_CONFIG", "SOPS_GPG_EXEC", "SOPS_PGP_FP", "SOPS_AGE_RECIPIENTS"):
            cls.env.pop(name, None)
        result = subprocess.run(
            [gpg, "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
             "--quick-generate-key", "Envchain Test <test@example.invalid>",
             "rsa2048", "encr", "0"], env=cls.env, capture_output=True, timeout=60)
        if result.returncode:
            # The key is disposable and has no passphrase, so gpg's own
            # diagnostics are safe to show and are the only clue on a runner.
            raise RuntimeError(
                "Could not generate disposable test recipient with " + gpg + ": "
                + result.stderr.decode(errors="replace").strip())
        listing = subprocess.check_output(
            [gpg, "--batch", "--with-colons", "--list-keys"], env=cls.env,
            stderr=subprocess.DEVNULL, text=True)
        cls.fingerprint = next(line.split(":")[9] for line in listing.splitlines()
                               if line.startswith("fpr:"))
        cls.config = cls.root / ".sops.yaml"
        cls.rule = "creation_rules:\n  - pgp: " + cls.fingerprint + "\n"
        cls.config.write_text(cls.rule, encoding="utf-8")
        cls.seeds = {}
        for name, values in (("first", {"MARKER": "first", "FIRST_ONLY": "kept"}),
                             ("second", {"MARKER": "second"})):
            encrypted = subprocess.run(
                ["sops", "encrypt", "--input-type", "json", "--output-type", "dotenv",
                 "--filename-override", str(cls.profiles / (name + ".env"))],
                input=json.dumps(values).encode(), env=cls.env, cwd=cls.profiles,
                capture_output=True, timeout=30)
            if encrypted.returncode:
                raise RuntimeError("Could not encrypt disposable test profile")
            cls.seeds[name] = encrypted.stdout

    @staticmethod
    def gnupg_home(gpg, home):
        """Return the GNUPGHOME spelling understood by the gpg in use.

        The gpg shipped with Git for Windows is an MSYS program: it reads a
        drive-letter path as relative to the current directory, so it can
        neither create its keyring nor reach its agent. Such a build sits next
        to ``cygpath``, which gives the POSIX spelling it expects. A native
        GnuPG has no ``cygpath`` beside it and keeps the Windows path.

        Parameters
        ----------
        gpg : str
            Absolute path of the gpg executable found in ``PATH``.
        home : pathlib.Path
            Disposable GnuPG home directory.

        Returns
        -------
        str
            Value to export as ``GNUPGHOME``.
        """
        cygpath = Path(gpg).with_name("cygpath.exe")
        if os.name == "nt" and cygpath.is_file():
            return subprocess.check_output(
                [str(cygpath), "-u", str(home)], text=True, timeout=10).strip()
        return str(home)

    @classmethod
    def tearDownClass(cls):
        """Stop the disposable agent and remove its keys and encrypted files."""
        gpgconf = shutil.which("gpgconf")
        if gpgconf:
            subprocess.run([gpgconf, "--kill", "gpg-agent"], env=cls.env,
                           capture_output=True, timeout=10)
        cls.temp.cleanup()

    def setUp(self):
        """Restore independent ciphertext and configuration for each test."""
        self.config.write_text(self.rule, encoding="utf-8")
        for name, ciphertext in self.seeds.items():
            (self.profiles / (name + ".env")).write_bytes(ciphertext)
        (self.profiles / "broken.env").write_text("invalid ciphertext\n", encoding="utf-8")

    def run_cli(self, *arguments, data=None, env=None):
        """Run the standalone entry point with bounded, captured streams."""
        return subprocess.run([sys.executable, str(SCRIPT), *arguments],
                              env=env or self.env, input=data, text=True,
                              capture_output=True, timeout=30)

    def assert_child(self, profiles, expression, *arguments):
        """Assert child behavior without sending its environment to stdout."""
        result = self.run_cli(profiles, sys.executable, "-c", expression, *arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_help_and_usage(self):
        """Help succeeds and incomplete requests use the usage exit code."""
        self.assertEqual(self.run_cli("--help").returncode, 0)
        for args in ((), ("first",), ("first", "--"), ("--set", "first")):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args).returncode, 64)

    def test_version_flag_names_the_distribution(self):
        """The version flag prints the distribution name and a version."""
        result = self.run_cli("--version")
        self.assertEqual(result.returncode, 0)
        name, _, version = result.stdout.strip().partition(" ")
        self.assertEqual(name, "envchain-sops")
        self.assertTrue(version)

    def test_completion_prints_a_script_any_shell_can_evaluate(self):
        """Each script names its shell and keeps LF line endings, even on Windows."""
        for shell, marker in (("bash", b"complete -F _envchain envchain"),
                              ("zsh", b"#compdef envchain")):
            with self.subTest(shell=shell):
                script = subprocess.check_output(
                    [sys.executable, str(SCRIPT), "--completion", shell],
                    env=self.env, timeout=30)
                self.assertIn(marker, script)
                self.assertNotIn(b"\r\n", script)

    def test_completion_usage_errors(self):
        """A missing, unknown or surplus argument prints no script."""
        for args in (("--completion",), ("--completion", "fish"), ("--completion", "bash", "zsh"),
                     ("--complete-variables",), ("--complete-variables", "../first")):
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 64)
                self.assertEqual(result.stdout, "")

    def test_completed_variables_are_read_without_decrypting(self):
        """Names come from the ciphertext alone: neither SOPS nor the key is needed."""
        env = dict(self.env, PATH="", GNUPGHOME=str(self.root / "no-keys"))
        result = self.run_cli("--complete-variables", "first", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(result.stdout.splitlines()), ["FIRST_ONLY", "MARKER"])
        missing = self.run_cli("--complete-variables", "missing", env=env)
        self.assertEqual((missing.returncode, missing.stdout), (0, ""))

    def test_merges_profiles_left_to_right(self):
        """Later profiles override duplicates while retaining other names."""
        self.assert_child("first,second", 'import os; assert os.environ["MARKER"] == "second"; '
                          'assert os.environ["FIRST_ONLY"] == "kept"')
        self.assert_child("second,first", 'import os; assert os.environ["MARKER"] == "first"')

    def test_preserves_parent_environment(self):
        """Decrypted values are passed to children without changing the caller."""
        before = os.environ.get("MARKER")
        self.assert_child("first", 'import os; assert os.environ["MARKER"] == "first"')
        self.assertEqual(os.environ.get("MARKER"), before)

    def test_literal_argument_boundaries(self):
        """Empty strings, Unicode and shell syntax remain literal arguments."""
        arguments = ["", "two words", "single'quote", '"double"', "line\nbreak",
                     "$(exit 99)", "; exit 99", "*", "\\", "café", "C:\\with spaces\\"]
        result = self.run_cli("first,second", sys.executable, "-c",
                              "import json,sys; print(json.dumps(sys.argv[1:]))", *arguments)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), arguments)

    def test_nested_invocations(self):
        """Existing nested invocation syntax continues to merge environments."""
        self.assert_child("first", 'import subprocess,sys; '
                          'sys.exit(subprocess.call([sys.executable,sys.argv[1],"second",'
                          'sys.executable,"-c",\'import os; assert os.environ["MARKER"] == "second"\']))',
                          str(SCRIPT))

    def test_streams_and_exit_status(self):
        """Child stdin, stdout, stderr and status pass through unchanged."""
        result = self.run_cli("first", "--", sys.executable, "-c",
                              'import sys; sys.stdout.write(sys.stdin.read()); '
                              'sys.stderr.write("child stderr\\n"); sys.exit(42)', data="payload\n")
        self.assertEqual(result.returncode, 42)
        self.assertEqual(result.stdout, "payload\n")
        self.assertEqual(result.stderr, "child stderr\n")

    def test_missing_or_broken_later_profile_blocks_child(self):
        """No child starts until all requested profiles have decrypted."""
        marker = self.root / "must-not-run"
        for profiles in ("first,absent", "first,broken"):
            result = self.run_cli(profiles, sys.executable, "-c",
                                  "from pathlib import Path; import sys; Path(sys.argv[1]).touch()",
                                  str(marker))
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(marker.exists())

    def test_invalid_profile_names(self):
        """Traversal, empty entries and Windows devices fail consistently."""
        for profile in ("../first", "/first", "first,", ",first", "first,,second",
                        "first,../second", "CON", "nul.data", "COM1", "LPT9", "first."):
            with self.subTest(profile=profile):
                self.assertEqual(self.run_cli(profile, sys.executable).returncode, 64)

    def test_missing_executable(self):
        """Missing targets report the conventional exit status."""
        self.assertEqual(self.run_cli("first", "envchain-missing-executable").returncode, 127)

    def test_default_profile_directory(self):
        """Profile lookup uses the user configuration directory without ENVCHAIN_DIR."""
        home = self.root / "fake-home"
        roaming = home / "AppData" / "Roaming"
        default = (roaming if os.name == "nt" else home / ".config") / "envchain"
        default.mkdir(parents=True, exist_ok=True)
        (default / "first.env").write_bytes(self.seeds["first"])
        environment = dict(self.env, HOME=str(home), USERPROFILE=str(home),
                           APPDATA=str(roaming))
        environment.pop("ENVCHAIN_DIR")
        environment.pop("XDG_CONFIG_HOME", None)
        result = self.run_cli("first", sys.executable, "-c", "pass", env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_creates_ciphertext_without_plaintext_files(self):
        """Creation uses stdin and writes only encrypted profile content."""
        result = self.run_cli("--set", "created", "FIRST", "EMPTY", data="synthetic-value\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("synthetic-value", result.stderr)
        profile = self.profiles / "created.env"
        self.assertNotIn(b"synthetic-value", profile.read_bytes())
        if os.name != "nt":
            self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
        self.assert_child("created", 'import os; assert os.environ["FIRST"] == "synthetic-value"; '
                          'assert os.environ["EMPTY"] == ""')
        self.assertEqual(list(self.profiles.glob(".envchain-*.env")), [])

    def test_updates_only_named_variables_and_preserves_recipients(self):
        """Updates work even after creation rules no longer match."""
        profile = self.profiles / "first.env"
        recipients = [line for line in profile.read_bytes().splitlines()
                      if line.startswith(b"sops_pgp__")]
        self.config.write_text("creation_rules: []\n", encoding="utf-8")
        result = self.run_cli("--set", "--noecho", "first", "MARKER", data="replacement\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_child("first", 'import os; assert os.environ["MARKER"] == "replacement"; '
                          'assert os.environ["FIRST_ONLY"] == "kept"')
        self.assertEqual([line for line in profile.read_bytes().splitlines()
                          if line.startswith(b"sops_pgp__")], recipients)

    def test_eof_preserves_original_ciphertext(self):
        """An incomplete prompt never commits a partial update."""
        before = (self.profiles / "first.env").read_bytes()
        result = self.run_cli("--set", "first", "ONE", "TWO", data="one\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.profiles / "first.env").read_bytes(), before)

    def test_broken_ciphertext_is_not_replaced(self):
        """Failed decryption cannot erase an existing encrypted profile."""
        profile = self.profiles / "broken.env"
        before = profile.read_bytes()
        result = self.run_cli("--set", "broken", "ONE", data="one\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(profile.read_bytes(), before)

    def test_failed_creation_leaves_no_profile(self):
        """Missing recipients do not leave plaintext or staging artifacts."""
        self.config.write_text("creation_rules: []\n", encoding="utf-8")
        profile = self.profiles / "failed-creation.env"
        result = self.run_cli("--set", "failed-creation", "VALUE", data="synthetic-secret\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(profile.exists())
        self.assertNotIn("synthetic-secret", result.stdout + result.stderr)
        self.assertEqual(list(self.profiles.glob(".envchain-*.env")), [])

    def assert_failure(self, result, operation, profile, *phrases):
        """Assert a one-line diagnostic naming the operation, profile and cause."""
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        diagnostic = result.stderr[result.stderr.index("envchain: "):]
        self.assertTrue(diagnostic.startswith(
            "envchain: SOPS %s failed for profile %s (exit " % (operation, profile)), diagnostic)
        self.assertEqual(diagnostic.count("\n"), 1, diagnostic)
        for phrase in phrases:
            self.assertIn(phrase, diagnostic)

    def test_explains_a_missing_sops_configuration(self):
        """Without any .sops.yaml, creation names the searched directory and the quickstart."""
        self.config.unlink()
        result = self.run_cli("--set", "no-config", "VALUE", data="synthetic-secret\n")
        self.assert_failure(result, "encrypt", "no-config", "no creation rule",
                            str(self.profiles), "#-quickstart")
        self.assertNotIn("synthetic-secret", result.stderr)

    def test_explains_creation_rules_that_do_not_match(self):
        """A .sops.yaml whose rules exclude the profile gets the same explanation."""
        self.config.write_text("creation_rules:\n  - path_regex: elsewhere\n    pgp: "
                               + self.fingerprint + "\n", encoding="utf-8")
        result = self.run_cli("--set", "no-rule", "VALUE", data="synthetic-secret\n")
        self.assert_failure(result, "encrypt", "no-rule", "no creation rule",
                            str(self.profiles), "#-quickstart")

    def test_explains_a_missing_decryption_key(self):
        """A keyring without the private key is reported by every decrypting flow."""
        # As short as "gnupg": macOS limits the length of the agent socket path.
        home = self.root / "nokey"
        home.mkdir(mode=0o700, exist_ok=True)
        env = dict(self.env, GNUPGHOME=self.gnupg_home(self.gpg, home))
        self.addCleanup(self.stop_agent, env)
        for args in (("first", sys.executable, "-c", "pass"), ("--list", "first"),
                     ("--unset", "first", "MARKER"), ("--set", "first", "MARKER")):
            with self.subTest(args=args):
                self.assert_failure(self.run_cli(*args, env=env), "decrypt", "first",
                                    "none of the keys", "age key", "gpg-agent")

    def test_explains_an_unreachable_gpg_agent(self):
        """A known PGP key without any agent behind it is told apart from a missing key."""
        home = self.root / "no-agent-gnupg"
        home.mkdir(mode=0o700, exist_ok=True)
        env = dict(self.env, GNUPGHOME=self.gnupg_home(self.gpg, home), LC_ALL="C")
        env.pop("LANGUAGE", None)
        public = subprocess.check_output([self.gpg, "--batch", "--export", self.fingerprint],
                                         env=self.env, timeout=30)
        # A server that only ever uses a forwarded agent disables autostart.
        (home / "gpg.conf").write_text("no-autostart\n", encoding="utf-8")
        subprocess.run([self.gpg, "--batch", "--import"], input=public, env=env,
                       capture_output=True, timeout=30, check=True)
        self.assert_failure(self.run_cli("first", sys.executable, "-c", "pass", env=env),
                            "decrypt", "first", "gpg-agent is unreachable", "SSH")

    def test_unrecognised_errors_never_quote_the_profile(self):
        """SOPS quotes a malformed dotenv line; envchain keeps it to itself."""
        (self.profiles / "broken.env").write_text("export synthetic-secret\n", encoding="utf-8")
        command = ["sops", "decrypt", "--input-type", "dotenv", "--output-type", "json",
                   str(self.profiles / "broken.env")]
        raw = subprocess.run(command, env=self.env, capture_output=True, timeout=30)
        self.assertIn(b"synthetic-secret", raw.stderr, "SOPS no longer quotes its input")
        result = self.run_cli("--list", "broken")
        self.assert_failure(result, "decrypt", "broken", "unrecognised SOPS error")
        self.assertNotIn("synthetic-secret", result.stderr)

    def stop_agent(self, env):
        """Stop the agent a disposable GnuPG home may have started."""
        gpgconf = shutil.which("gpgconf")
        if gpgconf:
            subprocess.run([gpgconf, "--kill", "gpg-agent"], env=env,
                           capture_output=True, timeout=10)

    def test_invalid_variable_names(self):
        """Assignments, reserved metadata and invalid identifiers are rejected."""
        for key in ("VALUE=data", "BAD-NAME", "1VALUE", "sops_version", "SOPS_VERSION"):
            with self.subTest(key=key):
                self.assertEqual(self.run_cli("--set", "first", key, data="one\n").returncode, 64)

    def test_values_remain_literal_and_duplicate_keys_prompt_once(self):
        """Quoted data and repeated variable names retain predictable meaning."""
        value = '  quotes\' " $() `literal` \\ café  '
        result = self.run_cli("--set", "literal", "VALUE", "VALUE", data=value + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_child("literal", 'import os,sys; assert os.environ["VALUE"] == sys.argv[1]', value)

    def test_set_accepts_the_keychain_envchain_options(self):
        """-s, --echo, -e and the passphrase flags all reach the normal set flow."""
        for index, options in enumerate((("-s",), ("--set", "--echo"), ("-s", "-e", "-n"),
                                         ("--set", "-n", "--echo"))):
            with self.subTest(options=options):
                profile = "compat%d" % index
                result = self.run_cli(*options, profile, "VALUE", data="compat-value\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_child(profile, 'import os; assert os.environ["VALUE"] == "compat-value"')

    def test_passphrase_options_are_ignored_with_a_notice(self):
        """Keychain access-control flags save the value and say they did nothing."""
        for index, option in enumerate(("--require-passphrase", "-p",
                                        "--no-require-passphrase", "-P")):
            with self.subTest(option=option):
                profile = "passphrase%d" % index
                result = self.run_cli("--set", option, profile, "VALUE", data="kept-value\n")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(option + " has no effect", result.stderr)
                self.assertNotIn("kept-value", result.stdout + result.stderr)
                self.assert_child(profile, 'import os; assert os.environ["VALUE"] == "kept-value"')

    def test_set_rejects_unknown_options(self):
        """An unrecognised option after --set is a usage error and saves nothing."""
        result = self.run_cli("--set", "--bogus", "unknown-option", "VALUE", data="one\n")
        self.assertEqual(result.returncode, 64)
        self.assertFalse((self.profiles / "unknown-option.env").exists())

    def test_list_prints_sorted_profile_names_only(self):
        """Lock files, staging files, other files and invalid names are not profiles."""
        directory = self.root / "listing"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir()
        for name in ("zeta.env", "alpha.env", ".alpha.env.lock", ".envchain-abc123.env",
                     "notes.txt", "bad name.env", "noextension"):
            (directory / name).write_text("placeholder\n", encoding="utf-8")
        (directory / "folder.env").mkdir()
        env = dict(self.env, ENVCHAIN_DIR=str(directory))
        for option in ("--list", "-l"):
            with self.subTest(option=option):
                result = self.run_cli(option, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), ["alpha", "zeta"])

    @unittest.skipIf(os.name == "nt", "POSIX symbolic links")
    def test_list_skips_symlinked_profiles(self):
        """A symlink is refused by the other flows, so it is not listed either."""
        directory = self.root / "listing-links"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir()
        (directory / "real.env").write_text("placeholder\n", encoding="utf-8")
        (directory / "link.env").symlink_to(directory / "real.env")
        result = self.run_cli("--list", env=dict(self.env, ENVCHAIN_DIR=str(directory)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["real"])

    def test_list_without_a_profile_directory_prints_nothing(self):
        """A directory that was never created simply holds no profile."""
        env = dict(self.env, ENVCHAIN_DIR=str(self.root / "never-created"))
        result = self.run_cli("--list", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.root / "never-created").exists())

    def test_list_profile_prints_variable_names_never_values(self):
        """Listing one profile shows what it defines without decrypted values."""
        for option in ("--list", "-l"):
            with self.subTest(option=option):
                result = self.run_cli(option, "first")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sorted(result.stdout.splitlines()), ["FIRST_ONLY", "MARKER"])
                self.assertNotIn("kept", result.stdout + result.stderr)

    @unittest.skipIf(os.name == "nt", "POSIX symbolic links")
    def test_list_profile_refuses_a_symlinked_profile(self):
        """Naming a symlink never decrypts its target, as --list never shows it."""
        link = self.profiles / "linked-list.env"
        link.unlink(missing_ok=True)
        link.symlink_to(self.profiles / "first.env")
        try:
            result = self.run_cli("--list", "linked-list")
            self.assertEqual(result.returncode, 64)
            self.assertEqual(result.stdout, "")
        finally:
            link.unlink(missing_ok=True)

    def test_list_failures(self):
        """Missing and broken profiles fail, value options and extra names are usage errors."""
        self.assertEqual(self.run_cli("--list", "absent").returncode, 66)
        broken = self.run_cli("--list", "broken")
        self.assertNotEqual(broken.returncode, 0)
        self.assertEqual(broken.stdout, "")
        self.assertEqual(self.run_cli("--list", "../first").returncode, 64)
        for args in (("first", "second"), ("first", "--show-value"), ("--show-value",)):
            with self.subTest(args=args):
                result = self.run_cli("--list", *args)
                self.assertEqual(result.returncode, 64)
                self.assertEqual(result.stdout, "")

    def test_unset_removes_only_named_variables_and_preserves_recipients(self):
        """Removal works even after creation rules no longer match."""
        profile = self.profiles / "first.env"
        recipients = [line for line in profile.read_bytes().splitlines()
                      if line.startswith(b"sops_pgp__")]
        self.config.write_text("creation_rules: []\n", encoding="utf-8")
        result = self.run_cli("--unset", "first", "MARKER", "MARKER")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assert_child("first", 'import os; assert "MARKER" not in os.environ; '
                          'assert os.environ["FIRST_ONLY"] == "kept"')
        self.assertEqual([line for line in profile.read_bytes().splitlines()
                          if line.startswith(b"sops_pgp__")], recipients)
        if os.name != "nt":
            self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.profiles.glob(".envchain-*.env")), [])

    def test_unset_ignores_variables_the_profile_does_not_hold(self):
        """Removing an absent name succeeds and leaves the ciphertext untouched."""
        profile = self.profiles / "first.env"
        before = profile.read_bytes()
        result = self.run_cli("--unset", "first", "NEVER_SET")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(profile.read_bytes(), before)
        mixed = self.run_cli("--unset", "first", "NEVER_SET", "MARKER")
        self.assertEqual(mixed.returncode, 0, mixed.stderr)
        self.assertEqual(self.run_cli("--list", "first").stdout.splitlines(), ["FIRST_ONLY"])

    def test_unset_of_the_last_variable_deletes_the_profile(self):
        """An emptied profile disappears from the directory and from --list."""
        result = self.run_cli("--unset", "second", "MARKER")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.profiles / "second.env").exists())
        self.assertNotIn("second", self.run_cli("--list").stdout.splitlines())
        self.assertEqual(self.run_cli("second", sys.executable, "-c", "pass").returncode, 66)

    def test_unset_failures_leave_profiles_untouched(self):
        """Missing, broken and misnamed targets change nothing on disk."""
        self.assertEqual(self.run_cli("--unset", "absent", "VALUE").returncode, 66)
        self.assertFalse((self.profiles / "absent.env").exists())
        self.assertFalse((self.profiles / ".absent.env.lock").exists())
        broken = self.profiles / "broken.env"
        before = broken.read_bytes()
        self.assertNotEqual(self.run_cli("--unset", "broken", "VALUE").returncode, 0)
        self.assertEqual(broken.read_bytes(), before)
        first = (self.profiles / "first.env").read_bytes()
        for args in (("first",), (), ("first", "BAD-NAME"), ("first", "sops_version"),
                     ("../first", "MARKER")):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli("--unset", *args).returncode, 64)
        self.assertEqual((self.profiles / "first.env").read_bytes(), first)

    @unittest.skipIf(os.name == "nt", "POSIX symbolic links")
    def test_unset_refuses_a_symlinked_profile(self):
        """Removal never writes through a symlink to another profile."""
        target = self.profiles / "first.env"
        before = target.read_bytes()
        link = self.profiles / "linked-unset.env"
        link.unlink(missing_ok=True)
        link.symlink_to(target)
        try:
            result = self.run_cli("--unset", "linked-unset", "MARKER")
            self.assertEqual(result.returncode, 64)
            self.assertEqual(target.read_bytes(), before)
            self.assertTrue(link.is_symlink())
        finally:
            link.unlink(missing_ok=True)

    def test_concurrent_writers_preserve_both_updates(self):
        """Profile locks serialize writers instead of losing unrelated updates."""
        commands = [[sys.executable, str(SCRIPT), "--set", "first", key]
                    for key in ("WRITER_ONE", "WRITER_TWO")]
        processes = [subprocess.Popen(command, env=self.env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for command in commands]
        for process in processes:
            process.stdin.write("test-value\n")
            process.stdin.flush()
        for process in processes:
            output, error = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, error)
        self.assert_child("first", 'import os; assert os.environ["WRITER_ONE"] == "test-value"; '
                          'assert os.environ["WRITER_TWO"] == "test-value"')

    @unittest.skipUnless(os.name == "nt", "Native Windows and PowerShell coverage")
    def test_powershell_calls_installed_native_command(self):
        """PowerShell passes comma profiles to the installed exe without arrays."""
        native = shutil.which("envchain")
        self.assertIsNotNone(native, "Install the package before the Windows tests")
        environment = dict(self.env, ENVCHAIN_TEST_NATIVE=native, ENVCHAIN_TEST_PYTHON=sys.executable)
        expression = ('& $env:ENVCHAIN_TEST_NATIVE first,second $env:ENVCHAIN_TEST_PYTHON '
                      '-c \'import os; assert os.environ["MARKER"] == "second"\'; exit $LASTEXITCODE')
        result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", expression],
                                env=environment, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def run_terminal_set(self, profile, value, *options):
        """Answer one --set prompt through a real pseudo-terminal and return its transcript."""
        import pty
        import select
        master, slave = pty.openpty()
        process = subprocess.Popen([sys.executable, str(SCRIPT), "--set", *options, profile, "VALUE"],
                                   env=self.env, stdin=slave, stdout=slave, stderr=slave,
                                   start_new_session=True, close_fds=True)
        os.close(slave)
        transcript = b""
        submitted = False
        prompt = profile.encode() + b".VALUE: "
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        transcript += os.read(master, 4096)
                    except OSError:
                        break
                if not submitted and prompt in transcript:
                    os.write(master, value + b"\n")
                    submitted = True
                if process.poll() is not None:
                    break
            self.assertTrue(submitted)
            self.assertEqual(process.wait(timeout=5), 0)
            # Drain whatever the terminal still holds, so echo checks see everything.
            while select.select([master], [], [], 0.1)[0]:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                transcript += chunk
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)
        return transcript

    @unittest.skipIf(os.name == "nt", "POSIX terminal coverage")
    def test_terminal_input_is_echoed_by_default(self):
        """Typed values are echoed, like envchain on macOS, so pastes can be checked."""
        transcript = self.run_terminal_set("terminal", b"echoed-synthetic-value")
        self.assertIn(b"echoed-synthetic-value", transcript)
        self.assert_child("terminal", 'import os; assert os.environ["VALUE"] == "echoed-synthetic-value"')

    @unittest.skipIf(os.name == "nt", "POSIX terminal coverage")
    def test_terminal_input_is_hidden_with_noecho(self):
        """--noecho and -n never echo a prompted profile value."""
        for option, profile in (("--noecho", "hidden"), ("-n", "short")):
            with self.subTest(option=option):
                value = b"hidden-synthetic-" + profile.encode()
                transcript = self.run_terminal_set(profile, value, option)
                self.assertNotIn(value, transcript)
                self.assert_child(profile, 'import os; assert os.environ["VALUE"] == "%s"'
                                  % value.decode())

    @unittest.skipIf(os.name == "nt", "POSIX symbolic links")
    def test_set_refuses_symlinked_profile_and_lock(self):
        """Updates never follow a symlink to an unrelated encrypted file."""
        profile = self.profiles / "first.env"
        original = profile.read_bytes()
        link = self.profiles / "symlink.env"
        link.symlink_to(profile)
        try:
            self.assertEqual(self.run_cli("--set", "symlink", "VALUE", data="one\n").returncode, 64)
            self.assertEqual(profile.read_bytes(), original)
        finally:
            link.unlink()
        lock = self.profiles / ".linked-lock.env.lock"
        lock.symlink_to(profile)
        try:
            self.assertEqual(self.run_cli("--set", "linked-lock", "VALUE", data="one\n").returncode, 64)
            self.assertEqual(profile.read_bytes(), original)
        finally:
            lock.unlink()


class SopsFailureTests(unittest.TestCase):
    """Check failure reports against canned SOPS output on any host."""

    SECRET = "synthetic-secret"
    # Every recognised wording is wrapped the way SOPS wraps it and surrounded
    # by a secret, so each explanation is also tested for leaks.
    CAUSES = {
        "missing config": ("encrypt", 1, "config file not found, or has no creation rules, "
                           "and no keys provided", "no creation rule"),
        "no matching rule": ("encrypt", 1, "error loading config: no matching creation rules found",
                             "no creation rule"),
        "no key": ("decrypt", 128, "gpg: decryption failed: No secret key", "none of the keys"),
        "no agent": ("decrypt", 128, "gpg: no gpg-agent running in\n      | this session",
                     "gpg-agent is unreachable"),
        "lost agent": ("decrypt", 128, "gpg: can't connect to the\n      | gpg-agent: End of file",
                       "gpg-agent is unreachable"),
        "unknown": ("decrypt", 25, "Could not decrypt value", "unrecognised SOPS error"),
        "key phrase without the key status": ("decrypt", 1, "No agent running",
                                              "unrecognised SOPS error"),
    }

    def setUp(self):
        """Import a fresh module and prepare a profile directory."""
        spec = importlib.util.spec_from_file_location("envchain_sops", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        temporary = tempfile.TemporaryDirectory(prefix="envchain-test-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        (self.directory / "stored.env").write_text("placeholder\n", encoding="utf-8")

    def run_failing(self, operation, status, text, *arguments, **environment):
        """Run the CLI while one SOPS operation fails, and return its output.

        Parameters
        ----------
        operation : str
            SOPS subcommand that fails; ``decrypt`` succeeds otherwise.
        status : int
            Exit status of the failing operation.
        text : str
            Message SOPS prints, between two lines holding the secret.
        *arguments : str
            Command line of envchain.
        **environment : str
            Variables added to the environment.

        Returns
        -------
        tuple of (int, str)
            Exit status of envchain and everything it printed.
        """
        noise = "invalid line: TOKEN=" + self.SECRET

        def sops(command, **_):
            """Stand in for SOPS, failing only the requested operation."""
            if command[1] == operation:
                return subprocess.CompletedProcess(
                    command, status, self.SECRET.encode(), "\n".join((noise, text, noise)).encode())
            return subprocess.CompletedProcess(command, 0, b'{"TOKEN": "old", "KEPT": "old"}', b"")

        output = io.StringIO()
        variables = dict({"ENVCHAIN_DIR": str(self.directory), "SOPS_CONFIG": ""}, **environment)
        with (mock.patch.object(self.module, "sops_executable", return_value="sops"),
              mock.patch.object(self.module.subprocess, "run", side_effect=sops),
              mock.patch.dict(os.environ, variables),
              mock.patch.object(sys, "stdin", io.StringIO(self.SECRET + "\n")),
              contextlib.redirect_stdout(output), contextlib.redirect_stderr(output)):
            return self.module.main(list(arguments)), output.getvalue()

    def test_every_cause_is_explained_without_leaking_sops_output(self):
        """A secret in SOPS stderr or stdout never reaches the terminal."""
        for name, (operation, status, text, expected) in self.CAUSES.items():
            with self.subTest(cause=name):
                arguments = (("--set", "created", "TOKEN") if operation == "encrypt"
                             else ("--list", "stored"))
                code, output = self.run_failing(operation, status, text, *arguments)
                self.assertEqual(code, 1)
                self.assertIn(expected, output)
                self.assertIn("(exit %d)" % status, output)
                self.assertNotIn(self.SECRET, output)

    def test_names_the_failed_operation_and_profile(self):
        """Staging files never replace the profile name in the report."""
        for operation, arguments in (("encrypt", ("--set", "created", "TOKEN")),
                                     ("decrypt", ("stored", "command")),
                                     ("set", ("--set", "stored", "TOKEN")),
                                     ("unset", ("--unset", "stored", "TOKEN"))):
            with self.subTest(operation=operation):
                _, output = self.run_failing(operation, 1, "anything", *arguments)
                profile = "created" if operation == "encrypt" else "stored"
                self.assertIn("SOPS %s failed for profile %s " % (operation, profile), output)
                self.assertNotIn(self.SECRET, output)

    def test_missing_rule_points_at_sops_config_when_set(self):
        """SOPS_CONFIG replaces the directory search, so the report says so."""
        text = "error loading config: no matching creation rules found"
        _, output = self.run_failing("encrypt", 1, text, "--set", "created", "TOKEN",
                              SOPS_CONFIG="custom.yaml")
        self.assertIn("SOPS_CONFIG", output)
        self.assertNotIn(str(self.directory), output)


class ProfileDirectoryTests(unittest.TestCase):
    """Check where profiles are looked up when nothing is on the command line."""

    def setUp(self):
        """Import a fresh module without running its command entry point."""
        spec = importlib.util.spec_from_file_location("envchain_sops", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.home = Path(os.path.abspath(os.sep)) / "home" / "tester"

    def resolve(self, windows, **environment):
        """Resolve the profile directory for a platform and a bare environment.

        Parameters
        ----------
        windows : bool
            Whether to resolve as the Windows branch.
        **environment : str
            The only environment variables the resolution may see.

        Returns
        -------
        pathlib.Path
            The directory the module would use.
        """
        with (mock.patch.object(self.module, "WINDOWS", windows),
              mock.patch.dict(os.environ, environment, clear=True),
              mock.patch.object(self.module.Path, "home", return_value=self.home)):
            return self.module.profile_directory()

    def test_posix_defaults_to_the_home_config_directory(self):
        """Without any variable, profiles live under ~/.config/envchain."""
        self.assertEqual(self.resolve(False), self.home / ".config" / "envchain")

    def test_posix_honours_xdg_config_home(self):
        """An absolute XDG_CONFIG_HOME moves the default directory."""
        base = os.path.abspath(os.path.join(os.sep, "xdg", "config"))
        self.assertEqual(self.resolve(False, XDG_CONFIG_HOME=base),
                         Path(base) / "envchain")

    def test_posix_ignores_a_relative_xdg_config_home(self):
        """A relative XDG_CONFIG_HOME is invalid and falls back to ~/.config."""
        self.assertEqual(self.resolve(False, XDG_CONFIG_HOME="relative/config"),
                         self.home / ".config" / "envchain")

    def test_windows_uses_the_roaming_application_data(self):
        """Windows profiles live under %APPDATA%, not under an XDG path."""
        roaming = os.path.abspath(os.path.join(os.sep, "roaming"))
        self.assertEqual(self.resolve(True, APPDATA=roaming, XDG_CONFIG_HOME=roaming + "x"),
                         Path(roaming) / "envchain")

    def test_windows_without_appdata_falls_back_to_the_profile(self):
        """A missing APPDATA still resolves inside the user profile."""
        self.assertEqual(self.resolve(True),
                         self.home / "AppData" / "Roaming" / "envchain")

    def test_envchain_dir_overrides_every_default(self):
        """ENVCHAIN_DIR wins over XDG_CONFIG_HOME and APPDATA on both platforms."""
        chosen = os.path.abspath(os.path.join(os.sep, "chosen"))
        for windows in (False, True):
            with self.subTest(windows=windows):
                self.assertEqual(
                    self.resolve(windows, ENVCHAIN_DIR=chosen, APPDATA=chosen + "a",
                                 XDG_CONFIG_HOME=chosen + "x"),
                    Path(chosen))


class VersionTests(unittest.TestCase):
    """Check where the reported version comes from."""

    def setUp(self):
        """Import a fresh module without running its command entry point."""
        spec = importlib.util.spec_from_file_location("envchain_sops", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_reports_the_installed_package_version(self):
        """An installed package reports the version stored in its metadata."""
        with mock.patch.object(metadata, "version", return_value="1.2.3") as lookup:
            self.assertEqual(self.module.installed_version(), "1.2.3")
        lookup.assert_called_once_with("envchain-sops")

    def test_standalone_script_reports_an_unknown_version(self):
        """A script copied without package metadata still answers."""
        with mock.patch.object(metadata, "version",
                               side_effect=metadata.PackageNotFoundError):
            self.assertEqual(self.module.installed_version(), "0+unknown")


class PlatformTests(unittest.TestCase):
    """Exercise Windows-specific contracts without claiming native execution."""

    def setUp(self):
        """Import a fresh module without running its command entry point."""
        spec = importlib.util.spec_from_file_location("envchain_sops", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_windows_unset_matches_names_case_insensitively(self):
        """Windows removes the stored spelling of a name, once, whatever case is typed."""
        current = {"Token": "a", "OTHER": "b"}
        self.assertEqual(
            self.module.stored_names(current, ["TOKEN", "token", "MISSING"], windows=True),
            ["Token"])
        self.assertEqual(
            self.module.stored_names(current, ["TOKEN", "OTHER"], windows=False), ["OTHER"])

    def test_unset_keeps_a_profile_replaced_before_its_deletion(self):
        """Emptying a profile never deletes a version written after it was read."""
        with tempfile.TemporaryDirectory(prefix="envchain-test-") as name:
            directory = Path(name)
            profile = directory / "raced.env"
            profile.write_bytes(b"old ciphertext\n")

            def replaced_meanwhile(executable, path):
                """Stand in for SOPS while another writer replaces the profile."""
                profile.write_bytes(b"new ciphertext\n")
                return {"ONLY": "value"}

            with mock.patch.object(self.module, "decrypt", side_effect=replaced_meanwhile):
                with self.assertRaises(self.module.EnvchainError):
                    self.module.unset_variables("raced", ["ONLY"], directory, "sops")
            self.assertEqual(profile.read_bytes(), b"new ciphertext\n")

    def test_windows_names_are_case_insensitive(self):
        """The later profile wins even when names differ only in case."""
        result = self.module.merge_environment({"Path": "old", "Keep": "yes"},
                                               {"PATH": "new"}, windows=True)
        self.assertEqual(result, {"PATH": "new", "Keep": "yes"})

    def test_windows_executes_resolved_profile_path(self):
        """The profile's PATH selects the actual executable on Windows."""
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / "first.env"
            profile.touch()
            with (mock.patch.object(self.module, "WINDOWS", True),
                  mock.patch.object(self.module, "decrypt", return_value={"PATH": "profile-bin"}),
                  mock.patch.object(self.module.shutil, "which", return_value="C:/profile-bin/tool.exe"),
                  mock.patch.object(self.module.subprocess, "Popen") as popen):
                popen.return_value.wait.return_value = 42
                self.assertEqual(self.module.execute(["first"], ["tool", "argument"],
                                                     Path(directory), "sops"), 42)
                self.assertEqual(popen.call_args.args[0], ["C:/profile-bin/tool.exe", "argument"])

    def test_getpass_fallback_never_echoes_values(self):
        """An unavailable hidden console produces a safe failure."""
        with (mock.patch.object(self.module.sys.stdin, "isatty", return_value=True),
              mock.patch.object(self.module.getpass, "getpass", side_effect=getpass_warning)):
            with self.assertRaises(self.module.getpass.GetPassWarning):
                self.module.read_value("first", "VALUE", echo=False)


def getpass_warning(*args, **kwargs):
    """Simulate the stdlib fallback warning without consuming any value."""
    import warnings
    import getpass
    warnings.warn("Cannot disable echo", getpass.GetPassWarning)


if __name__ == "__main__":
    unittest.main(verbosity=2)
