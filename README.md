# envchain-sops

[![PyPI](https://img.shields.io/pypi/v/envchain-sops)](https://pypi.org/project/envchain-sops/)
[![Tests](https://github.com/obeone/envchain-sops/actions/workflows/test.yml/badge.svg)](https://github.com/obeone/envchain-sops/actions/workflows/test.yml)
![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python&logoColor=white)
![SOPS](https://img.shields.io/badge/SOPS-3.11+-orange)
![Platforms](https://img.shields.io/badge/platforms-Linux%20%7C%20Windows-lightgrey)
![Dependencies](https://img.shields.io/badge/runtime%20dependencies-none-green)
![License](https://img.shields.io/badge/License-MIT-green)

Run a command with SOPS-encrypted environment profiles on Linux or Windows.
The same Python implementation powers both systems. Installing the package
creates `envchain` on Linux and a native `envchain.exe` launcher on Windows.

---

## 🚀 Features

| | Feature | Details |
| --- | --- | --- |
| 🔐 | Encrypted profiles | SOPS dotenv files, PGP, age or cloud KMS recipients |
| ⚛️ | Post-quantum keys | Works with the keys age 1.4 generates by default (needs SOPS 3.12 or newer) |
| 🧩 | Profile stacking | `first,second` loads left to right, last value wins |
| 🖥️ | One codebase | Same module on Linux and Windows, standard library only |
| 🎯 | No shell in between | Arguments, streams and exit status pass through untouched |
| ✍️ | Safe updates | `--set` locks, stages, verifies and replaces atomically |
| 🧱 | Recipients preserved | Existing profiles keep their recipients on update |
| 🙈 | No plaintext on disk | Decrypted data stays in pipes and memory |

---

## 🤔 Why this version

The original [`envchain`](https://github.com/sorah/envchain) keeps secrets in
the operating system vault: the macOS Keychain, or a D-Bus Secret Service
such as GNOME Keyring on Linux. That design needs a desktop session with an
unlocked keyring, which is exactly what a server, an SSH session, a container
or a Windows machine does not have.

This version keeps the same command line and swaps the vault for
SOPS-encrypted files.

| | Original `envchain` | `envchain-sops` |
| --- | --- | --- |
| Storage | OS vault (Keychain, Secret Service) | SOPS-encrypted dotenv files |
| Headless Linux, SSH, containers | Needs a running, unlocked keyring | Works with a PGP or age key, or a cloud identity |
| Windows | No backend | Supported |
| Moving to another machine | Re-enter every secret | Copy or sync the encrypted files |
| Sharing a profile | Not possible | Add a recipient to the profile |
| Version control | Not possible | Profiles are ciphertext, safe to commit |
| Install | Compiled C, needs libsecret and readline on Linux | One Python file, standard library only |

### Secrets that only exist while you are connected

With PGP recipients, the private key does not have to live on the server at
all. Forward your local `gpg-agent` over SSH: the server holds the encrypted
profiles and your public key, and every decryption is performed by the agent
on your own machine, through the forwarded socket.

| Situation | What the server can do |
| --- | --- |
| You are connected over SSH | Decrypt profiles through your forwarded agent |
| You disconnect | Nothing: the socket is gone, profiles are ciphertext |
| The disk, a backup or a snapshot leaks | Nothing: no private key was ever stored there |
| A cron job or a compromised service runs later | Nothing, for the same reason |

The secrets are usable exactly as long as you are present, and unreachable
the rest of the time. A vault unlocked at boot, or a key file left on the
server, cannot offer that. A hardware token on your machine keeps working
too, with its PIN or touch confirmation.

Find the socket paths, on each side:

```bash
gpgconf --list-dir agent-extra-socket   # on your machine
gpgconf --list-dir agent-socket         # on the server
```

Then forward the first onto the second in `~/.ssh/config`:

```text
Host myserver
    RemoteForward <server agent-socket> <local agent-extra-socket>
```

On the server, import your public key (`gpg --import`) and set
`StreamLocalBindUnlink yes` in `sshd_config`, so a stale socket from a
previous session does not block the next forward.

While the session is open, anyone able to reach the forwarded socket on the
server (root included) can ask your agent to decrypt. Forward only to hosts
you trust, and prefer a key that asks for confirmation on each use.

### On macOS, use the Keychain version

macOS is deliberately not a target here. A Mac user is always logged in, so
the login Keychain is already unlocked and nothing beats it: use
[envchain-xtra](https://envchain-xtra.org/), the maintained Keychain fork,
which installs the same `envchain` command. Keep `envchain-sops` for the
machines where no such vault is open.

---

## ⚡ Quickstart

You need [SOPS](https://getsops.io/docs/) and
[age](https://github.com/FiloSottile/age#installation) in `PATH`. The setup
below is done once per machine; skip the steps you already have.

On Linux:

```bash
uv tool install envchain-sops

# Create an age key where SOPS looks for it
mkdir -m 700 -p ~/.config/sops/age ~/.config/envchain
age-keygen -o ~/.config/sops/age/keys.txt

# Tell SOPS to encrypt new profiles for that key
cat > ~/.config/envchain/.sops.yaml <<EOF
creation_rules:
  - age: $(age-keygen -y ~/.config/sops/age/keys.txt)
EOF
```

On Windows, in PowerShell, after [installing envchain](#windows):

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\sops\age", "$env:APPDATA\envchain"
age-keygen -o "$env:APPDATA\sops\age\keys.txt"
$recipient = age-keygen -y "$env:APPDATA\sops\age\keys.txt"
Set-Content -Encoding ascii "$env:APPDATA\envchain\.sops.yaml" "creation_rules:`n  - age: $recipient"
```

Then, on both, store a variable (you are prompted for its value) and run a
command with it:

```bash
envchain --set github GITHUB_TOKEN
envchain github gh repo list
```

- `keys.txt` is what decrypts your profiles: back it up, and keep it private.
- To use PGP, for example with a
  [forwarded `gpg-agent`](#secrets-that-only-exist-while-you-are-connected),
  skip the age key and write `- pgp: YOUR_KEY_FINGERPRINT` as the rule.
- With SOPS 3.11 and age 1.4 or newer, create the key with
  `age-keygen -pq=false`: the default post-quantum keys need SOPS 3.12.
- If you set `XDG_CONFIG_HOME`, use it in place of `~/.config` above.

---

## 📦 Installation

Requirements: Python 3.10 or newer, SOPS 3.11 or newer in `PATH`, and access
to the keys or cloud identity needed by your existing SOPS profiles. GnuPG is
required for PGP recipients; age recipients do not require GnuPG.
Post-quantum age keys, the default since age 1.4.0, need SOPS 3.12 or newer:
see [Post-quantum age keys](#post-quantum-age-keys).

Install SOPS using the
[official installation instructions](https://getsops.io/docs/).

### Linux

Install the released package from PyPI with `uv tool`:

```bash
uv tool install envchain-sops
envchain --version
```

Or with `pipx`:

```bash
pipx install envchain-sops
envchain --version
```

To install a checkout instead, replace `envchain-sops` with `.` in either
command.

Both install `envchain` in an isolated environment and expose it on `PATH`.

For an existing script installation, `envchain_sops.py` is also a standalone
executable script. It only imports the Python standard library. Copied that
way it carries no package metadata, so `--version` prints `0+unknown`.

### Windows

Open PowerShell in the directory that will hold the virtual environment:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install envchain-sops
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
envchain --version
```

This tool has no Python runtime dependencies.

The `PATH` assignment above lasts for the current PowerShell session. To use
the command in future sessions, add the virtual environment's `Scripts`
directory to your user `PATH`, or use its absolute executable path.

Your PGP or age key must also be available on Windows. Copying encrypted
profiles alone does not provide the ability to decrypt them.

---

## ⚙️ Configuration

| Setting | Default | Purpose |
| --- | --- | --- |
| `ENVCHAIN_DIR` | see below | Directory holding the `PROFILE.env` files |
| `.sops.yaml` | none | Creation rule for new profiles, searched by SOPS from the profile directory |

Without `ENVCHAIN_DIR`, profiles live in the user's configuration directory:

| Platform | Default profile directory |
| --- | --- |
| Linux | `$XDG_CONFIG_HOME/envchain`, which is `~/.config/envchain` unless you moved it |
| Windows | `%APPDATA%\envchain` |

Set `ENVCHAIN_DIR` once, in your shell profile, to keep them elsewhere, for
example in a synced or versioned directory:

```bash
export ENVCHAIN_DIR="$HOME/secrets/shared"
```

```powershell
$env:ENVCHAIN_DIR = 'D:\secrets\shared'
```

Profile names are flat ASCII names. Path traversal, empty comma elements,
Windows device names and trailing dots are rejected on both platforms.

On Linux, newly written profiles use mode `0600`. Windows files inherit their
directory's ACL; keep the profiles directory restricted to your Windows user.
SOPS encryption-selection rules still apply, including rules that
deliberately leave selected fields unencrypted. Configure those rules
consistently with the sensitivity of your environment variables.

### Post-quantum age keys

Since version 1.4.0, `age-keygen` generates post-quantum keys by default, and
age considers its older X25519 keys no longer fit for long-term
confidentiality: someone who copies a file today could decrypt it once a large
enough quantum computer exists. The
[age documentation](https://age-encryption.org/pq-warning) has the details.

You need SOPS 3.12 or newer on every machine that reads the profiles. SOPS
carries its own age library, so upgrading age alone is not enough. A
post-quantum recipient starts with `age1pq1` and is about 2000 characters
long.

The [quickstart](#-quickstart) creates such a key when age is recent enough.

#### Migrate existing profiles

Changing `.sops.yaml` only affects new profiles. `envchain --set` keeps the
recipients an existing profile already has, so each one must be migrated. The
commands below are for Linux; on Windows, the key file is
`%APPDATA%\sops\age\keys.txt` and the two `sops` commands are the same.

1. Add a new key next to the old one, which is still needed to decrypt:

   ```bash
   age-keygen >> ~/.config/sops/age/keys.txt
   ```

2. Replace the old recipient in `.sops.yaml` with the new public key.
3. Change the recipients of every profile, then renew its data key:

   ```bash
   cd "${ENVCHAIN_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/envchain}"
   for profile in *.env; do
     sops updatekeys --yes "$profile" && sops rotate --in-place "$profile"
   done
   ```

4. Check that `envchain --list PROFILE` works for each profile, then remove
   the old key from `keys.txt` once nothing else uses it.

A profile is only as strong as its weakest recipient. Keeping an `age1...`
X25519 key or a classic PGP key beside the new one keeps the profile
readable by whoever breaks that key.

Migration does not protect copies made before it, such as Git history,
backups or synced folders. If those may have leaked, replace the secrets
themselves.

---

## 🧰 Commands

```text
envchain PROFILE[,PROFILE...] [--] COMMAND [ARGUMENT...]
envchain (--set|-s) [--echo|-e] [--noecho|-n] PROFILE VARIABLE [VARIABLE...]
envchain --unset PROFILE VARIABLE [VARIABLE...]
envchain (--list|-l) [PROFILE]
envchain --completion (bash|zsh)
```

| Command | Effect |
| --- | --- |
| `envchain PROFILE COMMAND` | Run `COMMAND` with the profile's variables |
| `envchain A,B -- COMMAND` | Stack profiles; `--` ends envchain's own options |
| `envchain --set PROFILE VAR...` | Prompt for each value and update the profile |
| `envchain --set --noecho PROFILE VAR` | Same, with hidden input (`-n` for short) |
| `envchain --unset PROFILE VAR...` | Remove variables from the profile |
| `envchain --list` | Print the profile names |
| `envchain --list PROFILE` | Print the profile's variable names, never the values |
| `envchain --completion SHELL` | Print the completion script for `bash` or `zsh` |
| `envchain --version` | Print the version |
| `envchain --help` | Print usage |

### Run commands

```bash
envchain aws,cloudflare terraform plan
envchain github gh pr list
envchain staging,postgres -- psql -d app
```

```powershell
envchain aws,cloudflare terraform plan
envchain github pwsh -File .\release.ps1
envchain github powershell.exe -NoProfile -File .\release.ps1
envchain azure pwsh -NoProfile -Command 'Get-AzResourceGroup'
```

Profiles load from left to right. The last value wins when several profiles
define the same variable. Nested invocations remain supported. On Windows,
environment variable names are case-insensitive; a single profile must not
contain two names that differ only in case. When updating an existing name
with `--set`, use the spelling already stored in the profile.

Programs receive arguments directly, without a shell added by envchain.
Normal shell quoting still applies to what you type. PowerShell 7.3 or newer
is recommended for its modern handling of native command arguments. Windows
PowerShell 5.1 can discard empty arguments or alter embedded quotes before
envchain receives them. See Microsoft's
[native argument parsing documentation](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_parsing).

PowerShell aliases, functions and cmdlets run inside an explicitly launched
PowerShell process, as shown above. For batch files, launch their
interpreter explicitly, for example `envchain github cmd.exe /c build.cmd`.
In that case, `cmd.exe` applies its own parsing rules.

### Update profiles

```text
envchain --set cloudflare CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID
```

Values are echoed when typed in a terminal, like envchain on macOS, so a
pasted value can be checked before it is saved. Pass `--noecho` (or `-n`) to
hide them. When stdin is redirected, provide one line per variable. Values
are never passed on a command line. Repeated variable names prompt once.
Values must be single lines without NUL characters; empty values are
supported.

New profiles use the matching `.sops.yaml` creation rule. Existing profiles
keep their recipients even when creation rules change. Updates lock the
profile, stage ciphertext in the same directory, verify the decrypted result,
flush the staging file and replace the destination atomically. Failed
operations leave the existing profile unchanged. Lock files persist, but the
operating system releases their locks when the process exits or crashes.

### Remove variables and list profiles

```text
envchain --unset cloudflare CLOUDFLARE_ACCOUNT_ID
envchain --list
envchain --list cloudflare
```

`--unset` removes the named variables with the same lock, staging and
verification as `--set`, and keeps the profile's recipients. Names the
profile does not hold are ignored. Removing the last variable deletes the
profile file. On Windows a name matches whatever its case, so `TOKEN` removes
a stored `Token`.

`--list` (or `-l`) prints one profile name per line: the regular
`NAME.env` files of the profile directory. With a profile name it decrypts
that profile and prints its variable names, one per line. A symlinked
profile is refused, as it is left out of the plain `--list`. Values are never
printed: the `--show-value` option of other envchain versions is not
available.

### Shell completion

`envchain --completion SHELL` prints the script. Save it once where your
shell looks for completions, rather than running envchain at every shell
start.

For zsh, write it as `_envchain` in a directory of `$fpath`:

```zsh
mkdir -p ~/.zfunc
envchain --completion zsh > ~/.zfunc/_envchain
```

and add that directory in `~/.zshrc`, before `compinit` runs (with Oh My Zsh,
before `oh-my-zsh.sh` is sourced):

```zsh
fpath=(~/.zfunc $fpath)
```

For bash, the [bash-completion](https://github.com/scop/bash-completion)
package (version 2, installed by default on most Linux distributions) loads
the script from its user directory the first time you press TAB after
`envchain`:

```bash
dir="${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion}/completions"
mkdir -p "$dir"
envchain --completion bash > "$dir/envchain"
```

Without bash-completion, save the script anywhere and `source` that file
from `~/.bashrc`.

The script is a plain file and does not follow upgrades: write it again after
updating envchain-sops, so it knows any new option.

TAB then completes options, profile names (each element of `first,second`),
the variable names of `--set` and `--unset`, and the command to run. With the
`bash-completion` package loaded, or in zsh, the arguments of that command
are completed too.

Completion never decrypts anything, so TAB cannot trigger a PIN prompt:
SOPS leaves variable names readable in the encrypted file.

### Options kept for compatibility

Scripts written for the Keychain envchain keep working: `-s` stands for
`--set`, and `--echo` (`-e`) asks for the echoed input that is already the
default here. `--require-passphrase` (`-p`) and `--no-require-passphrase`
(`-P`) configure Keychain access control, which SOPS profiles do not have;
they are accepted after `--set`, reported on stderr and ignored.

### Development

| Command | Purpose |
| --- | --- |
| `python -m unittest discover -s tests -v` | Run the whole suite |
| `python -m unittest discover -s tests -k NAME` | Run the tests matching `NAME` |
| `python envchain_sops.py --version` | Run from the source tree, no install |
| `uv build` | Build the wheel and the source distribution |

### Releases

The version is the git tag, read at build time by `setuptools-scm`. Nothing
in the source holds a number to bump. Publishing a GitHub release on a tag of
the form `v1.2.3` builds version `1.2.3`, uploads it to PyPI through trusted
publishing and attaches the wheel and the source distribution to the release.
Builds between two tags get a development version on their own, such as
`1.2.4.dev3`.

```bash
gh release create v1.2.3 --generate-notes
```

Integration tests require SOPS and GnuPG in `PATH`. They generate disposable
recipients and never read personal profiles or use personal private keys.
The post-quantum tests also need age 1.4 and SOPS 3.12 or newer, and are
skipped otherwise.

The included GitHub Actions workflow runs Python 3.10 and 3.13 on Ubuntu and
Windows, including a native PowerShell invocation of the installed launcher.
These jobs use SOPS 3.11.0, the oldest supported release; one more job per
system uses a recent SOPS to run the post-quantum tests.
Windows execution has not been validated in the originating Linux session;
the workflow must run on a Windows runner to establish that result. See
`VERIFICATION.md` for what each release actually checked.

---

## 🔒 Security and process behavior

Decrypted data passes through process pipes and memory. The wrapper does not
create plaintext temporary files or print decrypted values. SOPS diagnostics
are never printed because they may contain sensitive data. envchain names the
operation and the profile that failed, and explains the causes it recognises
in its own words: no matching creation rule, no usable key, unreachable
`gpg-agent`. The child command's own output is inherited and remains the
command's responsibility.

All profiles must decrypt successfully before the command starts. The
caller's environment is unchanged. Child stdin, stdout, stderr and exit
status pass through. POSIX uses process replacement to retain PID and signal
behavior. Windows waits for the child; console Ctrl+C reaches the child, with
a five second cleanup interval before termination if it remains running.

---

## 🏗️ Architecture

```mermaid
flowchart TB
    CLI[envchain CLI] --> V[Validate profile and variable names]
    V --> RUN{Mode}

    subgraph Run [Run a command]
        D[sops decrypt each profile] --> M[Merge left to right]
        M --> P{Platform}
        P -->|POSIX| X[execvpe, replaces the process]
        P -->|Windows| W[Popen, wait, forward exit status]
    end

    subgraph Set [Update a profile]
        L[Lock profile] --> R[Decrypt current values]
        R --> I[Read new values from terminal or stdin]
        I --> S[Stage ciphertext next to the profile]
        S --> C[Decrypt staging file and compare]
        C --> A[fsync, then atomic replace]
    end

    RUN -->|PROFILE COMMAND| D
    RUN -->|--set| L
    D -.-> SOPS[(SOPS)]
    R -.-> SOPS
    S -.-> SOPS
    C -.-> SOPS
```

---

## 📝 License

MIT, see [LICENSE](LICENSE).

Made by Grégoire Compagnon (obeone)
