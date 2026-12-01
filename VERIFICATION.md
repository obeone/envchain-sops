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
