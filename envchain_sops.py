#!/usr/bin/env python3
"""Run commands with SOPS profiles on POSIX and Windows without plaintext files."""

from contextlib import contextmanager
import errno
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import warnings

DISTRIBUTION = "envchain-sops"
WINDOWS = sys.platform == "win32"
PROFILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    prefix + str(number) for prefix in ("COM", "LPT") for number in range(1, 10)
}
QUICKSTART = "https://github.com/obeone/envchain-sops#-quickstart"
# Exit status SOPS reserves for "no master key could decrypt the data key".
SOPS_KEY_UNAVAILABLE = 128
# Both wordings mean that SOPS found no recipient for a new profile.
NO_CREATION_RULE = re.compile("no matching creation rules found"
                              "|config file not found, or has no creation rules")
# gpg translates its messages, so other languages get the no-usable-key
# diagnostic, which mentions the agent too. Forcing a language here would also
# change the PIN prompts of an agent started by this call.
AGENT_UNREACHABLE = re.compile("no gpg-agent running in this session"
                               "|can't connect to the (?:gpg-)?agent|No agent running")
USAGE = """Usage: envchain PROFILE[,PROFILE...] [--] COMMAND [ARGUMENT...]
       envchain (--set|-s) [--echo|-e] [--noecho|-n] PROFILE VARIABLE [VARIABLE...]
       envchain --unset PROFILE VARIABLE [VARIABLE...]
       envchain (--list|-l) [PROFILE]
       envchain --completion (bash|zsh)

Load SOPS-encrypted PROFILE.env files into COMMAND.
Profiles load left to right; later profiles override earlier variables.
Profiles live in ~/.config/envchain (XDG_CONFIG_HOME is honoured), or in
%APPDATA%\\envchain on Windows. Set ENVCHAIN_DIR to use another directory.
--set prompts for each value and updates only the named variables.
Typed values are echoed so pasted input can be checked; --noecho hides them.
--unset removes the named variables; a profile left empty is deleted.
--list prints the profile names, or the variable names of PROFILE.
--completion prints a completion script to save where the shell loads them.
--require-passphrase (-p) and --no-require-passphrase (-P) are accepted after
--set for compatibility with the Keychain envchain and have no effect.
Requires Python >= 3.10 and SOPS >= 3.11 in PATH.

Examples:
  envchain aws,cloudflare terraform plan
  envchain github pwsh -File release.ps1
"""
# Both scripts call envchain back for names, with --list and the undocumented
# --complete-variables. Neither decrypts, so TAB never asks for a PIN.
BASH_COMPLETION = r"""# bash completion for envchain
# Save it where bash-completion 2 loads it on the first TAB:
#   dir=${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion}/completions
#   mkdir -p "$dir" && envchain --completion bash > "$dir/envchain"

# Add the names printed by an envchain query: PREFIX WORD QUERY...
# A read loop takes them literally, where compgen -W would expand them.
_envchain_names() {
    local prefix=$1 word=$2 name
    shift 2
    while IFS= read -r name; do
        name=${name%$'\r'}
        [[ $name == "$word"* ]] && COMPREPLY+=("$prefix$name")
    done < <(command envchain "$@" 2>/dev/null </dev/null)
}

# Complete the wrapped command, whose name is the word at INDEX.
_envchain_command() {
    local index=$1 cur=${COMP_WORDS[COMP_CWORD]} name
    # bash-completion, when loaded, completes any command and its arguments.
    if declare -F _comp_command_offset >/dev/null; then
        _comp_command_offset "$index"
    elif declare -F _command_offset >/dev/null; then
        _command_offset "$index"
    else
        if (( COMP_CWORD == index )); then
            while IFS= read -r name; do
                COMPREPLY+=("$name")
            done < <(compgen -c -- "$cur" | sort -u)
        fi
        # Without a match, readline completes file names. bash 3.2 lacks compopt.
        compopt -o bashdefault -o default 2>/dev/null
    fi
}

# Dispatch on the first word, which selects the envchain mode.
_envchain() {
    local cur=${COMP_WORDS[COMP_CWORD]} mode=${COMP_WORDS[1]} index=2 prefix=
    COMPREPLY=()
    if (( COMP_CWORD == 1 )); then
        if [[ $cur == -* ]]; then
            COMPREPLY=($(compgen -W '--set --unset --list --completion --help --version' -- "$cur"))
        else
            # Complete the last element of a comma-separated list.
            [[ $cur == *,* ]] && prefix=${cur%,*},
            _envchain_names "$prefix" "${cur##*,}" --list
        fi
        return
    fi
    case $mode in
        --set|-s|--unset)
            if [[ $mode != --unset ]]; then
                while (( index < COMP_CWORD )) && [[ ${COMP_WORDS[index]} == -* ]]; do
                    index=$((index + 1))
                done
            fi
            if (( COMP_CWORD > index )); then
                _envchain_names '' "$cur" --complete-variables "${COMP_WORDS[index]}"
            elif [[ $cur != -* ]]; then
                _envchain_names '' "$cur" --list
            elif [[ $mode != --unset ]]; then
                COMPREPLY=($(compgen -W '--echo --noecho' -- "$cur"))
            fi
            ;;
        --list|-l)
            (( COMP_CWORD == 2 )) && _envchain_names '' "$cur" --list
            ;;
        --completion)
            (( COMP_CWORD == 2 )) && COMPREPLY=($(compgen -W 'bash zsh' -- "$cur"))
            ;;
        -*) ;;
        *)
            (( COMP_CWORD > 2 )) && [[ ${COMP_WORDS[2]} == -- ]] && index=3
            _envchain_command "$index"
            ;;
    esac
}

complete -F _envchain envchain
"""
ZSH_COMPLETION = r"""#compdef envchain
# zsh completion for envchain
# Save it as _envchain in a directory that ~/.zshrc adds to $fpath before
# compinit runs, for example:
#   mkdir -p ~/.zfunc && envchain --completion zsh > ~/.zfunc/_envchain

# Offer the names printed by an envchain query: TAG DESCRIPTION QUERY...
_envchain_names() {
    local tag=$1 description=$2 expl
    local -a names
    shift 2
    names=(${(f)"$(command envchain "$@" 2>/dev/null </dev/null)"})
    _wanted $tag expl $description compadd -a names
}

# Dispatch on the first word, which selects the envchain mode.
_envchain() {
    local mode=$words[2] index=3 expl
    local -a choices
    if (( CURRENT == 2 )); then
        if [[ $PREFIX == -* ]]; then
            choices=(
                '--set:prompt for variables and store them'
                '--unset:remove variables from a profile'
                '--list:print profile or variable names'
                '--completion:print a shell completion script'
                '--help:print usage'
                '--version:print the version'
            )
            _describe -o option choices
        else
            # Complete the last element of a comma-separated list.
            compset -P '*,'
            _envchain_names profiles profile --list
        fi
        return
    fi
    case $mode in
        (--set|-s|--unset)
            if [[ $mode != --unset ]]; then
                while (( index < CURRENT )) && [[ $words[index] == -* ]]; do
                    (( index += 1 ))
                done
            fi
            if (( CURRENT > index )); then
                _envchain_names variables variable --complete-variables "$words[index]"
            elif [[ $PREFIX != -* ]]; then
                _envchain_names profiles profile --list
            elif [[ $mode != --unset ]]; then
                choices=('--echo:show typed values' '--noecho:hide typed values')
                _describe -o option choices
            fi
            ;;
        (--list|-l)
            (( CURRENT == 3 )) && _envchain_names profiles profile --list
            ;;
        (--completion)
            (( CURRENT == 3 )) && _wanted shells expl shell compadd bash zsh
            ;;
        (-*) ;;
        (*)
            # Drop envchain's own words, then complete the wrapped command.
            (( CURRENT > 3 )) && [[ $words[3] == -- ]] && index=4
            shift $(( index - 1 )) words
            (( CURRENT -= index - 1 ))
            _normal
            ;;
    esac
}

# Autoloaded from $fpath, this file is the body of _envchain: run it at once.
if [[ $funcstack[1] == _envchain ]]; then
    _envchain "$@"
else
    compdef _envchain envchain
fi
"""
COMPLETIONS = {"bash": BASH_COMPLETION, "zsh": ZSH_COMPLETION}


class EnvchainError(Exception):
    """Carry a value-free CLI diagnostic and a conventional exit status."""

    def __init__(self, message, code=1):
        """Store the safe diagnostic separately from the exit status."""
        super().__init__(message)
        self.code = code


def installed_version():
    """Return the version recorded when the package was installed.

    The version comes from the git tag at build time, so the source holds no
    number to keep in step. The metadata import is deferred to this function
    because it would otherwise slow down every wrapped command for a value
    only ``--version`` prints.

    Returns
    -------
    str
        The installed distribution version, or ``0+unknown`` when the module
        runs as a standalone script without package metadata.
    """
    from importlib import metadata

    try:
        return metadata.version(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return "0+unknown"


def validate_profile(name):
    """Reject paths and names that cannot refer to ordinary Windows files."""
    if (not PROFILE.fullmatch(name) or name.endswith(".")
            or name.split(".", 1)[0].upper() in DEVICES):
        raise EnvchainError("invalid profile name", 64)
    return name


def validate_variable(name):
    """Allow flat environment names, excluding SOPS dotenv metadata names."""
    if not VARIABLE.fullmatch(name) or name.lower().startswith("sops_"):
        raise EnvchainError("invalid variable name; pass names only, without values", 64)
    return name


def profile_directory():
    """Resolve the directory that holds the encrypted profiles.

    ``ENVCHAIN_DIR`` wins when set. Otherwise profiles live in the user's
    configuration directory: ``$XDG_CONFIG_HOME/envchain`` on POSIX, falling
    back to ``~/.config/envchain``, and ``%APPDATA%\\envchain`` on Windows.

    Returns
    -------
    pathlib.Path
        Absolute path of the profile directory, which may not exist yet.
    """
    override = os.environ.get("ENVCHAIN_DIR")
    if override:
        return Path(override).absolute()
    if WINDOWS:
        roaming = os.environ.get("APPDATA")
        base = Path(roaming) if roaming else Path.home() / "AppData" / "Roaming"
    else:
        configured = os.environ.get("XDG_CONFIG_HOME", "")
        # The XDG specification tells applications to ignore a relative path.
        base = Path(configured) if os.path.isabs(configured) else Path.home() / ".config"
    return base / "envchain"


def sops_executable():
    """Resolve SOPS before adding profile variables to a child's environment."""
    executable = shutil.which("sops")
    if not executable:
        raise EnvchainError("sops is not available in PATH", 127)
    if WINDOWS and Path(executable).suffix.lower() in (".cmd", ".bat"):
        raise EnvchainError("sops must be a native executable", 126)
    return str(Path(executable).absolute())


def explain_failure(operation, directory, status, diagnostics):
    """Turn a SOPS failure into a fixed explanation that cannot leak a value.

    SOPS quotes its input in some errors, for example the whole line of a
    dotenv file it cannot parse. Its text is therefore only searched for known
    phrases: nothing from it, not even a matched part, enters the result.

    Parameters
    ----------
    operation : str
        SOPS subcommand that failed.
    directory : pathlib.Path
        Profile directory, where SOPS starts looking for ``.sops.yaml``.
    status : int
        SOPS exit status.
    diagnostics : bytes
        Raw SOPS stderr, possibly holding secret values.

    Returns
    -------
    str
        Explanation built only from constants and ``directory``.
    """
    # SOPS wraps key errors in a "| " gutter, which can split any phrase.
    text = re.sub(r"[\s|]+", " ", diagnostics.decode("utf-8", "replace"))
    if operation == "encrypt" and NO_CREATION_RULE.search(text):
        searched = ("the file named by SOPS_CONFIG" if os.environ.get("SOPS_CONFIG")
                    else ".sops.yaml in " + str(directory) + " or its parent directories")
        return "no creation rule matches this profile in " + searched + "; see " + QUICKSTART
    if status == SOPS_KEY_UNAVAILABLE:
        if AGENT_UNREACHABLE.search(text):
            return ("gpg-agent is unreachable, so PGP keys cannot be used; if the agent is "
                    "forwarded over SSH, check that the connection is open")
        return ("none of the keys it is encrypted for could be used; check that your age key, "
                "PGP secret key (or forwarded gpg-agent) or cloud identity is available "
                "and unlocked")
    return "unrecognised SOPS error, not shown because it may contain secret values"


def run_sops(executable, arguments, directory, profile, data=None):
    """Run one SOPS operation, keeping secret payloads in pipes.

    Parameters
    ----------
    executable : str
        Absolute path of the SOPS executable.
    arguments : list of str
        SOPS arguments, starting with the subcommand.
    directory : pathlib.Path
        Profile directory, used as working directory.
    profile : str
        Profile named in diagnostics; ``arguments`` may hold a staging path.
    data : bytes, optional
        Payload for standard input.

    Returns
    -------
    bytes
        SOPS standard output.

    Raises
    ------
    EnvchainError
        If SOPS fails. The message never contains SOPS output.
    """
    result = subprocess.run([executable, *arguments], cwd=directory, input=data,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        operation = arguments[0]
        raise EnvchainError("SOPS %s failed for profile %s (exit %s): %s; no changes committed" % (
            operation, profile, result.returncode,
            explain_failure(operation, directory, result.returncode, result.stderr)))
    return result.stdout


def decrypt(executable, path, profile=None):
    """Decode one authenticated dotenv profile, rejecting unsafe env values.

    ``profile`` names the profile in diagnostics when ``path`` is a staging
    file; it defaults to the name ``path`` carries.
    """
    raw = run_sops(executable, ["decrypt", "--input-type", "dotenv",
                               "--output-type", "json", str(path)], path.parent,
                   profile or path.stem)
    try:
        values = json.loads(raw)
        if not isinstance(values, dict):
            raise ValueError
        seen = set()
        for key, value in values.items():
            validate_variable(key)
            if not isinstance(value, str) or "\0" in value:
                raise ValueError
            normalized = key.upper() if WINDOWS else key
            if normalized in seen:
                raise ValueError
            seen.add(normalized)
    except (TypeError, ValueError, EnvchainError):
        raise EnvchainError("profile contains invalid environment data") from None
    return values


def merge_environment(environment, values, windows=WINDOWS):
    """Apply profile precedence using Windows' case-insensitive name rules."""
    if windows:
        names = {name.upper() for name in values}
        environment = {key: value for key, value in environment.items()
                       if key.upper() not in names}
    return dict(environment, **values)


def execute(profiles, command, directory, executable):
    """Decrypt all profiles before directly launching the inherited command."""
    paths = [directory / (name + ".env") for name in profiles]
    for path in paths:
        if not path.is_file():
            raise EnvchainError("encrypted profile is missing or unreadable: " + str(path), 66)
    environment = dict(os.environ)
    for path in paths:
        environment = merge_environment(environment, decrypt(executable, path))
    if not WINDOWS:
        # Replacing this process retains the original terminal, PID and signals.
        os.execvpe(command[0], command, environment)
    search_path = next((value for key, value in environment.items() if key.upper() == "PATH"), os.defpath)
    target = shutil.which(command[0], path=search_path)
    if not target:
        raise EnvchainError("executable not found", 127)
    if target and Path(target).suffix.lower() in (".cmd", ".bat"):
        # Windows may invoke a shell for batch files even with shell=False.
        raise EnvchainError("launch batch files explicitly with cmd.exe /c", 126)
    # CreateProcess does not use env's PATH to resolve the initial executable.
    child = subprocess.Popen([target, *command[1:]], env=environment)
    try:
        return child.wait()
    except KeyboardInterrupt:
        # Console children already receive Ctrl+C. Give them time to clean up.
        try:
            return child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.terminate()
            child.wait()
            return 130


def require_regular(path):
    """Refuse symlinks, junctions and special files before encrypted updates."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if not stat.S_ISREG(info.st_mode) or reparse:
        raise EnvchainError("profile and lock must be regular files", 64)


@contextmanager
def profile_lock(path):
    """Serialize writers with crash-released OS file locks on both platforms."""
    require_regular(path)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        require_regular(path)
        opened = os.fstat(descriptor)
        current = path.stat()
        if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
            raise EnvchainError("lock changed concurrently")
        if WINDOWS:
            import msvcrt
            # A byte-range lock may extend beyond EOF, so an empty lock is valid.
            deadline = time.monotonic() + 60
            while True:
                try:
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if time.monotonic() >= deadline:
                        raise EnvchainError("timed out waiting for profile lock") from None
                    time.sleep(0.1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if WINDOWS:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def read_value(profile, key, echo=True):
    """Read echoed or hidden console input, or one line per value from a pipe."""
    prompt = profile + "." + key + ": "
    if not echo and sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass(prompt)
    else:
        print(prompt, end="", file=sys.stderr, flush=True)
        value = sys.stdin.readline()
        if value == "":
            raise EOFError
        value = value.removesuffix("\n").removesuffix("\r")
    if "\0" in value or "\r" in value or "\n" in value:
        # dotenv serializes line breaks, so reject values it cannot round-trip.
        raise EnvchainError("values must be single lines without NUL characters")
    return value


def require_unchanged(path, original):
    """Refuse to touch a profile that is no longer the one read under the lock.

    The lock only holds back writers that take it. ``sops edit`` or a file
    synchroniser can still replace the profile meanwhile, and overwriting or
    deleting that newer version would lose it.

    Parameters
    ----------
    path : pathlib.Path
        Profile about to be replaced or deleted.
    original : bytes or None
        Ciphertext read under the lock, ``None`` when the profile is new.

    Raises
    ------
    EnvchainError
        If the profile is not a regular file or its content changed.
    """
    require_regular(path)
    if (path.read_bytes() if path.exists() else None) != original:
        raise EnvchainError("profile changed concurrently; refusing to overwrite it")


def stored_names(current, keys, windows=WINDOWS):
    """Map requested variable names to the spelling a profile stores.

    Windows environment names are case-insensitive, so ``TOKEN`` must remove
    a stored ``Token``: left alone, that variable would still reach the next
    command. ``decrypt`` already rejects a profile holding two names that
    differ only by case, so each request matches at most one stored name.

    Parameters
    ----------
    current : dict
        Decrypted variables of the profile.
    keys : list of str
        Requested variable names.
    windows : bool, optional
        Whether to match names case-insensitively.

    Returns
    -------
    list of str
        Stored names to remove, without duplicates, in request order.
    """
    if not windows:
        return [key for key in keys if key in current]
    spelling = {name.upper(): name for name in current}
    return list(dict.fromkeys(spelling[key.upper()] for key in keys
                              if key.upper() in spelling))


def commit_staging(executable, staging, path, original, expected):
    """Verify a staged ciphertext, then atomically replace the profile with it.

    Parameters
    ----------
    executable : str
        Absolute path of the SOPS executable.
    staging : pathlib.Path
        Encrypted candidate, in the same directory as ``path``.
    path : pathlib.Path
        Profile to replace.
    original : bytes or None
        Ciphertext read under the lock, ``None`` when the profile is new.
    expected : dict
        Variables the candidate must decrypt to.

    Raises
    ------
    EnvchainError
        If the candidate decrypts to anything else, or if the profile changed
        since ``original`` was read. The profile is left untouched.
    """
    if decrypt(executable, staging, path.stem) != expected:
        raise EnvchainError("encrypted profile verification failed; profile unchanged")
    require_unchanged(path, original)
    if not WINDOWS:
        os.chmod(staging, 0o600)
    with staging.open("rb+") as stored:
        os.fsync(stored.fileno())
    os.replace(staging, path)


def save_profile(profile, keys, directory, executable, echo=True):
    """Verify ciphertext and atomically commit a complete encrypted update."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / (profile + ".env")
    with profile_lock(directory / ("." + profile + ".env.lock")):
        require_regular(path)
        original = path.read_bytes() if path.exists() else None
        current = decrypt(executable, path) if original is not None else {}
        values = {key: read_value(profile, key, echo) for key in keys}
        expected = dict(current, **values)
        descriptor, filename = tempfile.mkstemp(prefix=".envchain-", suffix=".env", dir=directory)
        staging = Path(filename)
        try:
            with os.fdopen(descriptor, "wb") as destination:
                if original is not None:
                    destination.write(original)
                else:
                    # Omit the filename to use stdin portably, including Windows.
                    encrypted = run_sops(executable, ["encrypt", "--input-type", "json",
                        "--output-type", "dotenv", "--filename-override", str(path)],
                        directory, profile, json.dumps(expected).encode("utf-8"))
                    destination.write(encrypted)
            if original is not None:
                # Updating a ciphertext copy retains the original recipients.
                for key, value in values.items():
                    run_sops(executable, ["set", "--value-stdin", str(staging), json.dumps([key])],
                             directory, profile, json.dumps(value).encode("utf-8"))
            commit_staging(executable, staging, path, original, expected)
        finally:
            staging.unlink(missing_ok=True)


def unset_variables(profile, keys, directory, executable):
    """Remove variables from an existing profile, keeping its recipients.

    Names the profile does not hold are ignored, so the call is idempotent.
    A profile left without any variable is deleted: SOPS has nothing to
    authenticate in an empty document, and the Keychain envchain likewise
    stops listing a namespace once its last variable is gone.

    Parameters
    ----------
    profile : str
        Validated profile name.
    keys : list of str
        Validated variable names to remove.
    directory : pathlib.Path
        Profile directory.
    executable : str
        Absolute path of the SOPS executable.

    Raises
    ------
    EnvchainError
        If the profile is missing, cannot be decrypted, or changed while the
        update was staged. The profile is left untouched.
    """
    path = directory / (profile + ".env")
    if not path.is_file():
        raise EnvchainError("encrypted profile is missing or unreadable: " + str(path), 66)
    with profile_lock(directory / ("." + profile + ".env.lock")):
        require_regular(path)
        original = path.read_bytes()
        current = decrypt(executable, path)
        removed = stored_names(current, keys)
        if not removed:
            return
        expected = {key: value for key, value in current.items() if key not in removed}
        if not expected:
            require_unchanged(path, original)
            path.unlink()
            return
        descriptor, filename = tempfile.mkstemp(prefix=".envchain-", suffix=".env", dir=directory)
        staging = Path(filename)
        try:
            with os.fdopen(descriptor, "wb") as destination:
                destination.write(original)
            # Editing a ciphertext copy retains the original recipients.
            for key in removed:
                run_sops(executable, ["unset", str(staging), json.dumps([key])], directory,
                         profile)
            commit_staging(executable, staging, path, original, expected)
        finally:
            staging.unlink(missing_ok=True)


def list_profiles(directory):
    """Return the names of the profiles stored in a directory.

    Only regular ``NAME.env`` files with a valid profile name count, which
    leaves out lock files, staging files and symlinks: the names returned are
    exactly those the run flow would accept.

    Parameters
    ----------
    directory : pathlib.Path
        Profile directory, which may not exist.

    Returns
    -------
    list of str
        Sorted profile names, empty when the directory does not exist.
    """
    names = []
    try:
        entries = list(directory.iterdir())
    except FileNotFoundError:
        return names
    for entry in entries:
        if entry.suffix != ".env":
            continue
        try:
            validate_profile(entry.stem)
            require_regular(entry)
        except EnvchainError:
            continue
        names.append(entry.stem)
    return sorted(names)


def list_variables(profile, directory, executable):
    """Return the variable names of one profile, never their values.

    The profile is decrypted rather than parsed, so the names come from a
    document whose integrity SOPS has checked.

    Parameters
    ----------
    profile : str
        Validated profile name.
    directory : pathlib.Path
        Profile directory.
    executable : str
        Absolute path of the SOPS executable.

    Returns
    -------
    list of str
        Variable names in the order the profile stores them.

    Raises
    ------
    EnvchainError
        If the profile is missing or cannot be decrypted.
    """
    path = directory / (profile + ".env")
    if not path.is_file():
        raise EnvchainError("encrypted profile is missing or unreadable: " + str(path), 66)
    # --list leaves symlinks out, so naming one must not decrypt its target.
    require_regular(path)
    return list(decrypt(executable, path))


def readable_names(profile, directory):
    """Return the variable names a profile shows without being decrypted.

    SOPS leaves dotenv names in clear. Shell completion reads them there
    because decrypting on TAB could raise a PIN prompt or ask for a token
    touch. The names are not authenticated, so they are only fit to be
    suggested: every other flow goes through ``decrypt``.

    Parameters
    ----------
    profile : str
        Validated profile name.
    directory : pathlib.Path
        Profile directory.

    Returns
    -------
    list of str
        Valid variable names in file order, without the SOPS metadata. Empty
        when the profile does not exist.

    Raises
    ------
    EnvchainError
        If the profile is not a regular file.
    """
    path = directory / (profile + ".env")
    require_regular(path)
    try:
        lines = path.read_bytes().decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        return []
    names = []
    for line in lines:
        name, separator, _ = line.partition("=")
        if not separator:
            continue
        try:
            names.append(validate_variable(name))
        except EnvchainError:
            continue
    return names


def completion_script(shell):
    """Return the completion script of a shell.

    Parameters
    ----------
    shell : str
        Shell name, ``bash`` or ``zsh``.

    Returns
    -------
    str
        Source to evaluate in that shell.

    Raises
    ------
    EnvchainError
        If the shell is not supported.
    """
    if shell not in COMPLETIONS:
        raise EnvchainError("unsupported shell; use " + " or ".join(COMPLETIONS), 64)
    return COMPLETIONS[shell]


def main(argv=None):
    """Parse the shared CLI contract and emit only value-free wrapper errors."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        if arguments in (["--help"], ["-h"]):
            print(USAGE, end="")
            return 0
        if arguments == ["--version"]:
            print(DISTRIBUTION + " " + installed_version())
            return 0
        if arguments and arguments[0] in ("--set", "-s"):
            arguments.pop(0)
            echo = True
            while arguments and arguments[0].startswith("-"):
                option = arguments.pop(0)
                if option in ("--noecho", "-n"):
                    echo = False
                elif option in ("--echo", "-e"):
                    echo = True
                elif option in ("--require-passphrase", "-p", "--no-require-passphrase", "-P"):
                    # Keychain access control has no SOPS counterpart. Accepting
                    # the flag keeps scripts written for the Keychain envchain
                    # working; saying so avoids implying a protection.
                    print("envchain: " + option + " has no effect on SOPS profiles; ignored",
                          file=sys.stderr)
                else:
                    raise EnvchainError(USAGE.rstrip(), 64)
            if len(arguments) < 2:
                raise EnvchainError(USAGE.rstrip(), 64)
            profile = validate_profile(arguments[0])
            keys = list(dict.fromkeys(validate_variable(key) for key in arguments[1:]))
            save_profile(profile, keys, profile_directory(), sops_executable(), echo)
            return 0
        if arguments and arguments[0] == "--unset":
            arguments.pop(0)
            if len(arguments) < 2:
                raise EnvchainError(USAGE.rstrip(), 64)
            profile = validate_profile(arguments[0])
            keys = list(dict.fromkeys(validate_variable(key) for key in arguments[1:]))
            unset_variables(profile, keys, profile_directory(), sops_executable())
            return 0
        if arguments and arguments[0] in ("--list", "-l"):
            arguments.pop(0)
            if len(arguments) > 1 or (arguments and arguments[0].startswith("-")):
                raise EnvchainError(USAGE.rstrip(), 64)
            if arguments:
                names = list_variables(validate_profile(arguments[0]), profile_directory(),
                                       sops_executable())
            else:
                names = list_profiles(profile_directory())
            for name in names:
                print(name)
            return 0
        if arguments and arguments[0] in ("--completion", "--complete-variables"):
            if len(arguments) != 2:
                raise EnvchainError(USAGE.rstrip(), 64)
            if arguments[0] == "--completion":
                script = completion_script(arguments[1])
                # POSIX shells on Windows cannot evaluate CRLF line endings.
                sys.stdout.reconfigure(newline="\n")
                print(script, end="")
            else:
                for name in readable_names(validate_profile(arguments[1]), profile_directory()):
                    print(name)
            return 0
        if len(arguments) < 2:
            raise EnvchainError(USAGE.rstrip(), 64)
        profiles = [validate_profile(name) for name in arguments.pop(0).split(",")]
        if arguments and arguments[0] == "--":
            arguments.pop(0)
        if not arguments:
            raise EnvchainError(USAGE.rstrip(), 64)
        return execute(profiles, arguments, profile_directory(), sops_executable())
    except EnvchainError as error:
        print("envchain: " + str(error), file=sys.stderr)
        return error.code
    except KeyboardInterrupt:
        print("envchain: cancelled", file=sys.stderr)
        return 130
    except EOFError:
        print("envchain: input ended before all values were supplied; profile unchanged", file=sys.stderr)
        return 1
    except getpass.GetPassWarning:
        print("envchain: cannot disable terminal echo; profile unchanged", file=sys.stderr)
        return 1
    except FileNotFoundError:
        print("envchain: executable or profile directory not found", file=sys.stderr)
        return 127
    except PermissionError:
        print("envchain: permission denied", file=sys.stderr)
        return 126
    except (OSError, ValueError) as error:
        # Exception messages can include payloads; report the class only.
        print("envchain: operation failed (" + type(error).__name__ + ")", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
