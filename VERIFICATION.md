# Verification record

Date: 2026-11-17.

- Linux integration and platform suite: 24 tests discovered, 23 passed, one
  skipped because it requires native Windows and PowerShell.
- Real SOPS 3.13.3 encryption and decryption with disposable GPG recipients.
- Checked profile precedence, nested calls, literal arguments, stream and
  exit-status preservation, invalid inputs, failed operations, concurrent
  writers, preserved recipients and hidden terminal input.
- Checked Windows environment-name precedence and executable resolution with
  isolated unit tests. These checks do not establish native Windows behavior.
- Built a universal Python wheel and source distribution, installed the wheel
  into an isolated Linux environment and checked its console entry point.
- Checked Python 3.10 syntax compatibility for the module and test suite.
- Installed the standalone module over the local Bash wrapper, retaining a
  backup, and loaded the existing home-assistant profile into an empty process
  without printing decrypted values or contacting the application.
- Included a Windows/Ubuntu CI matrix with Python 3.10 and 3.13, pinned SOPS
  3.11.0 and a native PowerShell test. This workflow has not been run.

Native Windows execution, Windows console prompts, locking, atomic replacement
and Ctrl+C behavior require validation on a Windows runner or Windows machine.

## 1.1.0 (2026-11-29)

- `--set` now echoes typed values by default, like envchain on macOS, so a
  pasted value can be checked; `--noecho` (or `-n`) hides them.
- Linux suite: 25 tests discovered, 24 passed, one skipped (native Windows and
  PowerShell). Pseudo-terminal tests cover echo by default and hidden input
  with `--noecho` and `-n`.
- Deployed to `~/.local/bin/envchain` on `claude`, previous version kept as
  `envchain.sops-1.0.0-20261129.bak`. Wheel, sdist and zip were not rebuilt.

## 1.2.0 (2026-11-29)

- The version now comes from the git tag through `setuptools-scm`; `--version`
  reads the installed package metadata. A script copied without metadata
  prints `0+unknown`.
- First CI run on GitHub Actions: Ubuntu and Windows, Python 3.10 and 3.13,
  all four jobs pass. On Windows 28 tests ran and 3 were skipped (the two
  pseudo-terminal tests and the symlink test), so the native PowerShell test
  of the installed launcher ran for the first time.
- The Windows fixture needed a fix: the gpg shipped with Git for Windows reads
  a drive-letter `GNUPGHOME` as a relative path. The tests now give it the
  POSIX spelling. The tool itself was not changed for this.
- macOS suite: 28 tests discovered, 27 passed, one skipped (native Windows and
  PowerShell).
- Windows console prompts, locking under contention, atomic replacement and
  Ctrl+C behavior are still only covered by mocked tests or not at all.
- First release published through the release workflow, which had never run
  before this tag.

## 2.0.0 (2026-11-29)

- Without `ENVCHAIN_DIR`, profiles are now read from `$XDG_CONFIG_HOME/envchain`
  (`~/.config/envchain`) on Linux and `%APPDATA%\envchain` on Windows, no
  longer from `~/secrets/shared`. The default changes, hence the major
  version.
- Six unit tests cover the directory resolution on both platforms, with the
  Windows branch mocked. The integration test for the default directory runs
  natively on the Ubuntu and Windows runners.
- macOS suite: 34 tests discovered, 33 passed, one skipped (native Windows and
  PowerShell). The CI matrix passed on the pull request.
- No profile was migrated: an existing `~/secrets/shared` needs `ENVCHAIN_DIR`
  or a move.

## 2.1.0 (2026-12-01)

- `--unset PROFILE VARIABLE...` removes variables, `--list` prints profile
  names and `--list PROFILE` the variable names of one profile, never values.
  `-s`, `--echo`/`-e` and the Keychain envchain passphrase flags are accepted
  after `--set`, the latter ignored with a notice. Existing command lines keep
  working, hence the minor version.
- Sixteen tests were added: the option aliases, both forms of `--list`,
  `--unset` keeping the other variables and the recipients, deleting a profile
  left empty, leaving profiles untouched on failure, refusing symlinked
  profiles, and keeping a profile that was replaced before its deletion.
- macOS suite: 50 tests discovered, 49 passed, one skipped (native Windows and
  PowerShell).
- CI matrix on `20ca596`, the last commit to change code: Ubuntu and Windows, Python 3.10 and 3.13,
  all four jobs pass. Ubuntu ran 50 tests with one skipped. Windows ran 50
  with six skipped: the two pseudo-terminal tests and the four symlink tests.
  The Ubuntu 3.10 job first failed while downloading SOPS (HTTP 403, rate
  limit) and passed when rerun.
- The case-insensitive name matching of `--unset` on Windows is covered by a
  mocked unit test only. `--list` and `--unset` ran on the Windows runners
  through the end-to-end tests, but their symlink refusals did not, and
  deleting a profile under contention there was not exercised.
- Nothing was installed or deployed from this version: no profile on a real
  machine was listed or modified with it.

## 2.2.0 (2026-12-13)

- `--completion bash` and `--completion zsh` print a completion script to
  save where the shell loads it: a file in `$fpath` for zsh, the
  bash-completion user directory for bash. TAB completes the options, profile
  names (also after a comma), variable names after `--set` and `--unset`, and
  the wrapped command. Existing command lines keep working, hence the minor
  version.
- Completion never decrypts. Variable names come from the profile ciphertext,
  where SOPS leaves them in clear without authenticating them, so they are
  only offered as suggestions.
- `tests/test_completion.py` presses TAB in interactive bash and zsh through a
  pseudo-terminal, with a `sops` stub whose use fails the test. It covers 17
  shared cases, zsh loading the script from `$fpath` and bash-completion
  loading it on the first TAB. Three tests in `tests/test_envchain.py` cover
  the printed script, usage errors and names read without decrypting.
  Breaking comma handling, the no-decrypt rule, `--` handling or the `$fpath`
  autoload each made the suite fail.
- macOS suite: 57 tests discovered, 55 passed, two skipped (native Windows and
  PowerShell, and the bash-completion loader, absent on macOS). Completion was
  also tried by hand with the system bash 3.2 and Homebrew bash 5, and in
  containers on Debian 12 (bash-completion 2.11), Debian 13 (2.16) and
  Ubuntu 24.04, with and without bash-completion loaded.
- CI matrix on `62409de`, the last commit to change code: Ubuntu and Windows,
  Python 3.10 and 3.13, all four jobs pass. Ubuntu ran 57 tests with one
  skipped, so the completion tests ran there. Windows ran 57 with ten skipped,
  the completion tests among them; the check that the script is printed with
  LF line endings ran and passed. An earlier push failed on Windows 3.13 while
  downloading SOPS (HTTP 403, rate limit).
- Completion was not tried in a POSIX shell on Windows (Git Bash, MSYS2), where
  only the LF line endings are tested. Nothing was installed or deployed from
  this version, and no real profile was completed with it.

## 2.2.1 (2026-12-25)

- SOPS failures name the operation and the profile, and explain a missing
  creation rule, unusable keys and an unreachable `gpg-agent`. SOPS stderr is
  searched for known phrases and never printed. Exit codes are unchanged,
  hence the patch version.
- Eight new tests: the three causes and the unknown-error fallback against
  real SOPS and GnuPG, then canned SOPS errors that surround every cause with
  a secret and check that it never reaches the output.
- An unreachable agent is only recognised when gpg speaks English. In French,
  gpg's messages were seen to differ, and the no-usable-key explanation is
  printed.
- The Linux quickstart was extracted from the README and run as written in
  fresh `python:3.13-slim` containers, with a throwaway key, a local wheel of
  this code and `gh` replaced by a stub. It passed with SOPS 3.13.3 and age
  1.4.0. With SOPS 3.11.0 and age 1.4.0 it passed with the documented
  `-pq=false` and failed without it.
- macOS suite: 65 tests discovered, 63 passed, two skipped (native Windows and
  PowerShell, and the bash-completion loader).
- CI matrix on `98586cb`: Ubuntu and Windows, Python 3.10 and 3.13, all four
  jobs pass. Ubuntu ran 65 tests with one skipped, Windows 65 with ten
  skipped. An earlier job failed while downloading SOPS (HTTP 403, rate limit)
  and passed when run again.
- The PowerShell quickstart was not run on Windows. The PGP variant was not
  followed from the README, and no real forwarded agent was used.
