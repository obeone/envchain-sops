# AGENTS.md

This file provides guidance to coding agents (Claude Code, Codex and others) when working with code in this repository.

## What this is

`envchain-sops` is a portable replacement for `envchain`: it decrypts
SOPS-encrypted dotenv profiles and runs a command with them in its
environment. One standard-library-only module, `envchain_sops.py`, serves
Linux and Windows, both as the `envchain` console entry point
(`envchain_sops:main`) and as a standalone executable script.

It exists for the machines where the original Keychain or Secret Service
`envchain` cannot work: headless Linux, SSH sessions, containers, Windows.
macOS is deliberately out of scope: there the Keychain-backed
[envchain-xtra](https://envchain-xtra.org/) is the right tool. The suite
passing on a Mac is a development convenience, not a support claim.

Native Windows behaviour is unverified until `.github/workflows/test.yml`
has passed on a Windows runner: only mocked unit tests
cover it (see `VERIFICATION.md`).

## Commands

Tests need `sops` (3.11 or newer) and `gpg` in `PATH`. They build a
disposable GPG home and never touch personal profiles or keys. The
post-quantum tests also need `age-keygen` 1.4 and SOPS 3.12, and are skipped
otherwise.

```bash
python3 -m unittest discover -s tests -v                    # full suite
python3 -m unittest discover -s tests -k test_nested        # tests matching a pattern
python3 -m unittest tests.test_envchain.EnvchainTests.test_help_and_usage
python3 envchain_sops.py --help                             # run without installing
uv build                                                    # wheel and sdist
```

No install step is needed before testing: the suite runs
`sys.executable envchain_sops.py` from the source tree. Only the
Windows-only PowerShell test uses the installed launcher. There is no linter
or formatter configured.

`uv tool install .` replaces the `envchain` already on `PATH`
(`~/.local/bin/envchain` on Greg's machines). Do not run it as a test.

## Architecture

Five flows share `main()`, and all speak to SOPS through `run_sops()`
(listing profile names and shell completion never call it).

**Run flow** (`envchain PROFILE[,PROFILE...] [--] COMMAND`):
`main` validates each profile name, then `execute` decrypts every profile
and merges them left to right before anything starts. All profiles must
decrypt or the child never runs. POSIX then calls `os.execvpe`, so the
wrapper disappears (PID and signals belong to the child). Windows resolves
the executable against the profile's `PATH` with `shutil.which`, refuses
`.cmd`/`.bat`, spawns with `Popen` and waits; on Ctrl+C it gives the child
five seconds before terminating it and returns 130.

**Set flow** (`envchain --set [--noecho|-n] PROFILE VARIABLE...`):
`save_profile` takes `profile_lock`, decrypts the existing profile, reads
values with `read_value`, then builds the result in a staging file created
by `mkstemp` in the profile directory. It decrypts the staging file and
compares it with the expected mapping, re-checks that the destination did
not change, fsyncs, and `os.replace`s it into place. Any failure leaves the
original untouched.

**Unset flow** (`envchain --unset PROFILE VARIABLE...`):
`unset_variables` follows the set flow (lock, ciphertext copy, `sops unset`
once per variable, `commit_staging`) and shares its verification and
replacement step. Names the profile does not hold are ignored; on Windows
`stored_names` matches them case-insensitively. A profile left with no
variable is deleted rather than stored empty, after `require_unchanged` has
confirmed it is still the ciphertext that was read.

**List flow** (`envchain --list [PROFILE]`): without a name, `list_profiles`
reads the directory and never calls SOPS. With a name, `list_variables`
decrypts the profile and prints its variable names only.

**Completion flow** (`envchain --completion (bash|zsh)`): `completion_script`
returns `BASH_COMPLETION` or `ZSH_COMPLETION`, kept in the module so a
standalone copy has them. The scripts call back `envchain --list` and the
undocumented `envchain --complete-variables PROFILE`, where `readable_names`
reads the names SOPS leaves in clear. A new option must be added to both
scripts.

**SOPS contract.** Profiles are dotenv on disk and JSON in memory:

- `sops decrypt --input-type dotenv --output-type json PATH`
- new profile: `sops encrypt --input-type json --output-type dotenv
  --filename-override PATH`, JSON on stdin, so `.sops.yaml` creation rules
  match the real profile path
- existing profile: copy the ciphertext to the staging file, then
  `sops set --value-stdin STAGING '["KEY"]'` once per variable
- removal: copy the ciphertext to the staging file, then
  `sops unset STAGING '["KEY"]'` once per variable

## Invariants worth knowing before editing

- The default profile directory is `$XDG_CONFIG_HOME/envchain`
  (`~/.config/envchain`) on POSIX and `%APPDATA%\envchain` on Windows.
  `ENVCHAIN_DIR` overrides both. Changing the default again would strand
  existing profiles.
- Plaintext only ever lives in pipes and memory. No plaintext temp file, no
  value on a command line, no decrypted value printed.
- SOPS stderr is captured and never printed (it can contain secrets: SOPS
  quotes a dotenv line it cannot parse). `explain_failure` only searches it
  for known phrases and answers with fixed text. Do not surface any part of
  SOPS output, matched or not, to help debugging.
- gpg translates its messages, so an unreachable agent is only recognised in
  English. Any other wording gets the no-usable-key explanation.
- `--list PROFILE` prints variable names only. There is no `--show-value`,
  redacted or not: adding one breaks the invariant above.
- Completion never decrypts: TAB must not raise a PIN prompt. The names it
  reads are not authenticated, so only suggestions may use `readable_names`.
- `--require-passphrase`, `--no-require-passphrase`, `-p` and `-P` are
  accepted after `--set` and ignored with a notice on stderr. They exist only
  so command lines written for the Keychain envchain keep working.
- An existing profile is updated with `sops set`, never re-encrypted, so its
  recipients survive a change of `.sops.yaml` creation rules. Switching the
  update path to decrypt-then-encrypt silently changes recipients. Moving a
  profile to a post-quantum age key therefore takes `sops updatekeys` and
  `sops rotate`, as the README describes.
- Post-quantum age recipients (`age1pq1...`) need SOPS 3.12: it embeds its own
  age library, so the installed `age` version does not matter for decryption.
  The minimum stays 3.11 for every other recipient.
- Variable names starting with `sops_` (any case) are rejected: they collide
  with SOPS dotenv metadata keys.
- Profile names are flat ASCII. Path separators, empty comma elements,
  Windows device names and trailing dots are rejected on every platform, not
  only on Windows.
- Profile, lock and staging files go through `require_regular`: symlinks,
  reparse points and non-regular files are refused. The lock file
  (`.PROFILE.env.lock`) is opened with `O_NOFOLLOW` and its identity is
  re-checked. Lock files persist by design.
- Locking is `fcntl.flock` on POSIX and a 60 second `msvcrt.locking` retry
  loop on Windows.
- Windows environment names are case-insensitive: `merge_environment`
  replaces by case-folded name, and a profile holding two names that differ
  only by case is an error.
- New files are `0600` and the profile directory `0700` on POSIX. Windows
  relies on the directory ACL.

## Tests

`tests/test_envchain.py` has two classes. `EnvchainTests` is end to end
against real SOPS and GnuPG: `setUpClass` generates a passphrase-less RSA key
in a temporary `GNUPGHOME`, writes a `.sops.yaml`, and points `ENVCHAIN_DIR`
at a directory whose name contains spaces. `PlatformTests` imports the
module and mocks `WINDOWS`, `shutil.which` and `Popen` to exercise the
Windows branches on any host.

Terminal prompt behaviour (echo by default, hidden with `--noecho`/`-n`) is
tested through a real pseudo-terminal in `run_terminal_set`; those tests and
the symlink test are skipped on Windows, the PowerShell test everywhere else.

`tests/test_age.py` runs the profile operations and the README migration with
disposable post-quantum age keys. CI covers it in the jobs that install a
recent SOPS; the others keep testing SOPS 3.11.0, where it is skipped.

`tests/test_completion.py` presses TAB in interactive bash and zsh sessions
through a pseudo-terminal, with placeholder profiles and a `sops` that must
not run. It needs neither GnuPG nor SOPS, and is skipped on Windows and for
any shell that is not installed. It installs the scripts the way the README
recommends (zsh `$fpath`, bash-completion user directory); the README never
recommends `eval` in a startup file.

## Releasing

The version is the git tag, read at build time by `setuptools-scm`
(`[tool.setuptools_scm]` in `pyproject.toml`). No file holds a version
number: do not add one back. `installed_version()` reads it from the package
metadata at run time, lazily, because that import is too slow for the run
flow; a standalone copy of the script reports `0+unknown`.

A release is a published GitHub release on a tag of the form `v1.2.3`:

```bash
gh release create v1.2.3 --generate-notes
```

`.github/workflows/release.yml` then builds, refuses to continue if the
built version is not the tag, publishes to PyPI by trusted publishing (the
`pypi` environment, no stored token) and attaches the files to the release.
A version published to PyPI can never be replaced, so the tag must be right
the first time. Use SemVer: patch for fixes, minor for new behaviour that
keeps the command line compatible, major otherwise.

Each release appends a dated section to `VERIFICATION.md` stating what was
run and, just as explicitly, what was not.
