"""Press TAB in real shells loaded with the generated completion scripts."""

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "envchain_sops.py"
# Where bash-completion 2 installs its loader on Debian and Ubuntu.
BASH_COMPLETION = Path("/usr/share/bash-completion/bash_completion")
# Shadows the command in the interactive shell, so that accepting a completed
# line prints its words. The completion itself runs "command envchain".
REPORTER = "envchain() { printf GOT; printf '<%s>' \"$@\"; echo; }\n"
REPORT = re.compile(rb"GOT((?:<[^>\r\n]*>)*)\r?\n")
# Typed text, then the words the shell must see once TAB has completed it.
CASES = (
    ("alp", ["alpha"]),
    ("alpha,be", ["alpha,beta"]),
    ("alpha,beta,gam", ["alpha,beta,gamma"]),
    ("--uns", ["--unset"]),
    ("--set --no", ["--set", "--noecho"]),
    ("--set be", ["--set", "beta"]),
    ("-s --noecho -e be", ["-s", "--noecho", "-e", "beta"]),
    ("--set --noecho alpha ALPHA_T", ["--set", "--noecho", "alpha", "ALPHA_TOKEN"]),
    ("--unset be", ["--unset", "beta"]),
    ("--unset alpha OTHER ALPHA_T", ["--unset", "alpha", "OTHER", "ALPHA_TOKEN"]),
    # SOPS metadata, missing profiles and surplus words offer nothing.
    ("--unset alpha sops_", ["--unset", "alpha", "sops_"]),
    ("--unset missing ALPHA_T", ["--unset", "missing", "ALPHA_T"]),
    ("--list be", ["--list", "beta"]),
    ("--list beta alp", ["--list", "beta", "alp"]),
    ("--completion z", ["--completion", "zsh"]),
    ("alpha envchain-test-to", ["alpha", "envchain-test-tool"]),
    ("alpha -- envchain-test-to", ["alpha", "--", "envchain-test-tool"]),
)


@unittest.skipIf(os.name == "nt", "POSIX terminal coverage")
class CompletionTests(unittest.TestCase):
    """Check what TAB produces, without GnuPG and with a SOPS that must not run."""

    def setUp(self):
        """Build placeholder profiles and a PATH leading to the source tree."""
        temporary = tempfile.TemporaryDirectory(prefix="envchain-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.binaries = self.root / "bin"
        self.profiles = self.root / "profiles with spaces"
        self.binaries.mkdir()
        self.profiles.mkdir()
        for name in ("alpha", "beta", "gamma"):
            (self.profiles / (name + ".env")).write_text(
                name.upper() + "_TOKEN=ENC[placeholder]\nOTHER=ENC[placeholder]\n"
                "sops_version=3.11.0\n", encoding="utf-8")
        (self.root / "example.txt").write_text("placeholder\n", encoding="utf-8")
        self.decrypted = self.root / "sops-was-called"
        self.executable("envchain", "exec %s %s \"$@\"" % (
            shlex.quote(sys.executable), shlex.quote(str(SCRIPT))))
        self.executable("sops", ": > %s; exit 1" % shlex.quote(str(self.decrypted)))
        self.executable("envchain-test-tool", "exit 0")
        self.env = dict(os.environ, HOME=str(self.root), ZDOTDIR=str(self.root),
                        ENVCHAIN_DIR=str(self.profiles), TERM="dumb", INPUTRC="/dev/null",
                        PATH=str(self.binaries) + os.pathsep + os.environ["PATH"])

    def executable(self, name, body):
        """Create a shell script at the front of the tested PATH."""
        path = self.binaries / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def press_tab(self, command, lines):
        """Complete and accept each line in one interactive shell.

        Parameters
        ----------
        command : list of str
            Interactive shell to launch; its startup file must load the
            completion script and the reporter.
        lines : list of str
            Text to type after ``envchain``, each followed by TAB and Enter.

        Returns
        -------
        list of list of str
            Words the shell passed to ``envchain`` for each line.
        """
        import pty
        import select
        master, slave = pty.openpty()
        process = subprocess.Popen(command, env=self.env, cwd=self.root, stdin=slave,
                                   stdout=slave, stderr=slave, start_new_session=True)
        os.close(slave)
        transcript = b""

        def wait_for(pattern, position):
            """Read the terminal until a pattern shows up after a position."""
            nonlocal transcript
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                found = pattern.search(transcript, position)
                if found:
                    return found
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        transcript += os.read(master, 4096)
                    except OSError:
                        break
            self.fail("%r not found in %r" % (pattern.pattern, transcript))

        prompt = re.compile(rb"READY> ")
        results = []
        try:
            position = wait_for(prompt, 0).end()
            for line in lines:
                os.write(master, b"envchain " + line.encode() + b"\t\n")
                report = wait_for(REPORT, position)
                results.append(re.findall(r"<([^>]*)>", report[1].decode()))
                position = wait_for(prompt, report.end()).end()
        finally:
            process.kill()
            process.wait()
            os.close(master)
        return results

    def check(self, command, cases):
        """Compare completed lines with expectations and rule out decryption."""
        results = self.press_tab(command, [line for line, _ in cases])
        for (line, expected), words in zip(cases, results):
            with self.subTest(line=line):
                self.assertEqual(words, expected)
        self.assertFalse(self.decrypted.exists(), "completion called SOPS")

    @unittest.skipUnless(shutil.which("bash"), "bash is not installed")
    def test_bash_completes_every_mode(self):
        """bash completes options, profiles, variables and the wrapped command."""
        startup = self.root / "bashrc"
        startup.write_text("PS1='READY> '\n" + REPORTER
                           + 'eval "$(command envchain --completion bash)"\n', encoding="utf-8")
        version = subprocess.check_output(["bash", "-c", "echo $BASH_VERSINFO"], text=True)
        cases = CASES
        if int(version) >= 4:
            # bash 3.2 has no compopt to ask for file names.
            cases += (("alpha cat exam", ["alpha", "cat", "example.txt"]),)
        self.check(["bash", "--noprofile", "--rcfile", str(startup), "-i"], cases)

    @unittest.skipUnless(shutil.which("bash") and BASH_COMPLETION.is_file(),
                         "bash-completion 2 is not installed")
    def test_bash_completion_loads_the_saved_script_on_demand(self):
        """Saved in the bash-completion user directory, the script works from the first TAB."""
        directory = self.root / ".local" / "share" / "bash-completion" / "completions"
        directory.mkdir(parents=True)
        (directory / "envchain").write_bytes(subprocess.check_output(
            [sys.executable, str(SCRIPT), "--completion", "bash"], timeout=30))
        for name in ("BASH_COMPLETION_USER_DIR", "XDG_DATA_HOME"):
            self.env.pop(name, None)
        startup = self.root / "bashrc"
        startup.write_text("PS1='READY> '\n. %s\n" % shlex.quote(str(BASH_COMPLETION))
                           + REPORTER, encoding="utf-8")
        self.check(["bash", "--noprofile", "--rcfile", str(startup), "-i"], CASES[:2])

    @unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
    def test_zsh_completes_every_mode(self):
        """zsh completes every mode, and the wrapped command's own arguments."""
        (self.root / ".zshrc").write_text(
            "PS1='READY> '\nautoload -Uz compinit && compinit -u -D\n" + REPORTER
            + 'eval "$(command envchain --completion zsh)"\n', encoding="utf-8")
        self.check(["zsh", "-d", "-i"], CASES + (
            ("alpha cat exam", ["alpha", "cat", "example.txt"]),
            ("alpha envchain be", ["alpha", "envchain", "beta"]),
        ))

    @unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
    def test_zsh_autoloads_the_script_from_fpath(self):
        """Saved as _envchain in fpath, the script works from the first TAB."""
        functions = self.root / "functions"
        functions.mkdir()
        (functions / "_envchain").write_bytes(subprocess.check_output(
            [sys.executable, str(SCRIPT), "--completion", "zsh"], timeout=30))
        (self.root / ".zshrc").write_text(
            "PS1='READY> '\nfpath=(%s $fpath)\n" % shlex.quote(str(functions))
            + "autoload -Uz compinit && compinit -u -D\n" + REPORTER, encoding="utf-8")
        self.check(["zsh", "-d", "-i"], CASES[:2])


if __name__ == "__main__":
    unittest.main()
