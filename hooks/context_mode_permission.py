#!/usr/bin/env python3
"""Approval for context-mode calls.

Where macOS sandbox-exec exists, a call that looks read-only is rewritten to run
in a sandbox, and the kernel enforces it: the matching only decides whether to
prompt. Elsewhere nothing enforces it, so a conservative classifier decides.
Every command and flag the classifier allows is listed: one flag missed by a
denylist would permit a write, while one missed here only costs a prompt.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys

PREFIX = "mcp__plugin_context-mode_context-mode__"
TOOL = PREFIX + "ctx_execute"
# context-mode declares these readOnly: true, so any input is approved.
READ_ONLY_TOOLS = {PREFIX + "ctx_search", PREFIX + "ctx_stats"}
OPT_IN = "SWE_WORKBENCH_CONTEXT_MODE_READONLY"
REQUEST_LIMIT = 256 * 1024
CODE_LIMIT = 64 * 1024
COMMAND_LIMIT = 8


class UnsafeShell(Exception):
    """Shell syntax outside the supported subset."""


def parse_commands(code: str) -> list[list[str]]:
    """Parse literal shell commands, rejecting unsupported syntax."""
    commands: list[list[str]] = []
    words: list[str] = []
    word: list[str] = []
    started = False
    quote = None
    last_operator = None
    i = 0

    def finish_word() -> None:
        nonlocal started, word
        if started:
            words.append("".join(word))
            word = []
            started = False

    def finish_command(operator: str) -> None:
        nonlocal words, last_operator
        finish_word()
        if not words:
            raise UnsafeShell
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
            raise UnsafeShell
        if words[0] in {
            "if",
            "then",
            "else",
            "elif",
            "fi",
            "for",
            "while",
            "until",
            "do",
            "done",
            "case",
            "esac",
            "function",
            "in",
            "!",
        }:
            raise UnsafeShell
        commands.append(words)
        words = []
        last_operator = operator

    while i < len(code):
        char = code[i]
        if ord(char) < 32 and char not in "\t\n" or ord(char) == 127:
            raise UnsafeShell
        if quote == "'":
            if char in "\n\t":
                raise UnsafeShell
            if char == "'":
                quote = None
            else:
                word.append(char)
        elif quote == '"':
            if char == '"':
                quote = None
            elif char in "$`\\\n\t":
                raise UnsafeShell
            else:
                word.append(char)
        elif char in "'\"":
            quote = char
            started = True
        elif char in " \t":
            finish_word()
        elif char in ";\n|&":
            operator = char
            if char in "|&" and code[i : i + 2] == char * 2:
                operator = char * 2
                i += 1
            elif char == "&":
                raise UnsafeShell
            finish_command(operator)
        elif char in "$`\\<>(){}*?[":
            raise UnsafeShell
        # Mid-word these are literal; "HEAD~1" is ordinary, "~/x" and "a=~" expand.
        elif char == "~" and (not word or word[-1] in "=:"):
            raise UnsafeShell
        # zsh expands a leading "=" to a command's path.
        elif char in "#=" and not word:
            raise UnsafeShell
        else:
            word.append(char)
            started = True
        i += 1
    if quote is not None:
        raise UnsafeShell
    finish_word()
    if words:
        finish_command("end")
    elif not commands or last_operator not in {";", "\n"}:
        raise UnsafeShell
    return commands


# Six digits: BSD tail, grep and cut allocate for the number before reading anything.
NUMBER = r"[+-]?[0-9]{1,6}"
RANGES = r"(?![0-9,-]*[0-9]{7})[0-9,-]+"
ANY = r"(?s).*"

# name -> (short flags, short flags taking a value, exact long flags, accepts -N)
OPTIONS = {
    "cat": ("AbEenstTuv", {}, (), False),
    "head": ("qv", {"n": NUMBER, "c": NUMBER}, (), True),
    "tail": ("qrv", {"n": NUMBER, "c": NUMBER}, (), True),
    "ls": (
        "1ACFGHLOPRSTUabcdefghiklmnopqrstux",
        {},
        ("--all", "--almost-all", "--color=never", "--color=auto"),
        False,
    ),
    "wc": ("clmwL", {}, (), False),
    # No -r/-R/-d/-f: a recursive search reads files nobody named.
    "grep": (
        "EFGHILPabchilnoqsvwxz",
        {"A": NUMBER, "B": NUMBER, "C": NUMBER, "m": NUMBER, "e": ANY},
        ("--color=never", "--count", "--line-number", "--ignore-case"),
        True,
    ),
    "sort": ("MRVbcdfghimnrsuz", {"k": r"[0-9A-Za-z.,]+", "t": r"."}, (), False),
    "uniq": ("cdiu", {"f": NUMBER, "s": NUMBER}, (), False),
    "cut": ("ns", {"b": RANGES, "c": RANGES, "f": RANGES, "d": r"."}, (), False),
}

_DIFF = {
    "--stat", "--numstat", "--shortstat", "--summary", "--name-only", "--name-status",
    "--patch", "--no-patch", "--no-color", "--color=never", "--no-ext-diff", "--no-textconv",
    "--no-renames", "--find-renames", "--ignore-all-space", "--word-diff", "--cached",
    "--staged", "--merge-base",
}
_LOG = _DIFF | {
    "--oneline", "--graph", "--all", "--decorate", "--no-decorate", "--reverse",
    "--no-merges", "--first-parent", "--follow", "--abbrev-commit",
}
_LOG_EQUALS = {
    "--format", "--pretty", "--max-count", "--since", "--until", "--author", "--grep",
    "--date", "--abbrev", "--unified", "--diff-filter", "--stat",
}
_ARG = r"[^-].*"
_PICKAXE = {"n": NUMBER, "S": _ARG, "G": _ARG}

# Git options whose value is optional are read from the same word only, never the next one.
ATTACHED = {"log": "UMC", "show": "U", "diff": "UMC", "blame": "MC"}

# subcommand -> (short flags, short flags taking a value, long flags, long=value flags, accepts -N)
GIT = {
    "log": ("psw", _PICKAXE, _LOG, _LOG_EQUALS, True),
    "show": ("psw", {"n": NUMBER}, _LOG, _LOG_EQUALS, True),
    "diff": ("pswR", {"S": _ARG, "G": _ARG}, _DIFF, {"--unified", "--diff-filter", "--stat", "--abbrev"}, False),
    "status": (
        "sbz",
        {},
        {"--short", "--branch", "--porcelain", "--long", "--ignored", "--no-renames", "-uno", "-uall"},
        {"--porcelain", "--untracked-files"},
        False,
    ),
    "grep": (
        "EFGHILPchilnow",
        {"e": _ARG, "A": NUMBER, "B": NUMBER, "C": NUMBER},
        {"--line-number", "--name-only", "--files-with-matches", "--count", "--cached",
         "--heading", "--break"},
        {"--max-depth"},
        True,
    ),
    "ls-files": (
        "cdmosz",
        {},
        {"--cached", "--modified", "--others", "--exclude-standard", "--stage", "--deleted",
         "--error-unmatch", "--full-name"},
        set(),
        False,
    ),
    "blame": ("eflnstw", {"L": r"[0-9]+(,[+]?[0-9]+)?"}, {"--porcelain", "--line-porcelain"}, {"--date"}, False),
    "rev-parse": (
        "q",
        {},
        {"--show-toplevel", "--abbrev-ref", "--short", "--verify", "--git-dir", "--quiet",
         "--git-common-dir", "--is-inside-work-tree", "--show-prefix", "--symbolic-full-name"},
        {"--short"},
        False,
    ),
}

SECRET_DIRS = {".ssh", ".aws", ".gnupg", ".kube", ".docker"}
SECRET_NAMES = {
    ".netrc", ".npmrc", ".pypirc", ".pgpass", ".usqlpass", ".git-credentials", ".vault-token",
    ".my.cnf", "credentials", "credentials.json", ".credentials.json", "credentials.toml",
    "application_default_credentials.json", "credentials.tfrc.json", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
}
SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx")
INODE_PREFIXES = {".vol", ".nofollow", ".resolve"}
SECRET_FOLDERS = (".config/usql", "application support/usql", ".config/gcloud")


def _text(value: str) -> bool:
    return bool(value) and len(value) <= 1024 and all(32 <= ord(char) <= 126 for char in value)


def _credential(path: str) -> bool:
    # Lowercased because the default macOS filesystem ignores case.
    parts = [part for part in path.lower().split("/") if part not in ("", ".")]
    if not parts:
        return False
    joined = "/".join(parts)
    return (
        any(part.startswith(".env") or part in SECRET_DIRS for part in parts)
        or parts[-1] in SECRET_NAMES
        or parts[-1].endswith(SECRET_SUFFIXES)
        or parts[-2:] == ["gh", "hosts.yml"]
        or any(folder in joined for folder in SECRET_FOLDERS)
        # Process memory, and macOS lookup of a file by inode instead of name.
        or (path.startswith("/") and (parts[0] == "proc" or bool(INODE_PREFIXES & set(parts))))
    )


def _safe_path(value: str, bases: list[str]) -> bool:
    """A file operand that names no credential and no device, from any candidate directory."""
    if value in ("-", "/dev/null"):
        return True
    if not _text(value) or _credential(value):
        return False
    candidates = [value] if value.startswith("/") else [os.path.join(base, value) for base in bases]
    for candidate in candidates:
        real = os.path.realpath(candidate)
        if _credential(real):
            return False
        if os.path.exists(real) and not (os.path.isfile(real) or os.path.isdir(real)):
            return False
    return bool(candidates)


def _split(args: list[str], name: str) -> tuple[list[str], set[str]] | None:
    """Operands and value-flag letters of a plain utility, or None for anything unlisted."""
    flags, values, long, numeric = OPTIONS[name]
    operands: list[str] = []
    seen: set[str] = set()
    options = True
    rest = iter(args)
    for arg in rest:
        if not options or arg == "-" or not arg.startswith("-"):
            operands.append(arg)
            continue
        # GNU reads a later "-x" as an option and BSD as a file, so refuse both.
        if operands:
            return None
        if arg == "--":
            options = False
        elif arg in long or (numeric and re.fullmatch(r"-[0-9]{1,6}", arg)):
            continue
        elif arg.startswith("--"):
            return None
        else:
            for index, letter in enumerate(arg[1:], 1):
                if letter in values:
                    value = arg[index + 1 :] or next(rest, None)
                    if value is None or not re.fullmatch(values[letter], value):
                        return None
                    seen.add(letter)
                    break
                if letter not in flags:
                    return None
    return operands, seen


# Engines grow with each repetition operator, and each jq comma can double the output.
REPETITIONS = 20
JQ_COMMAS = 4

# The jq filters that are approved. Anything else, including arithmetic, assignment,
# object constructors, variables and "..", has no token and prompts.
JQ_TOKEN = re.compile(
    r"""(?P<space>\s+)
    |(?P<each>\.?\[\])
    |(?P<open>(?:select|map)\()
    |(?P<close>\))
    |(?P<comma>,)
    |\.?\[(?:-?[0-9]+|"[^"\\]*")\]
    |\.[A-Za-z_][A-Za-z0-9_]*
    |\.(?!\.)
    |"[^"\\]*"
    |[0-9]+(?:\.[0-9]+)?(?![.A-Za-z0-9_])
    |(?P<pipe>\|)
    |(?P<operator>==|!=|<=|>=|[<>]|(?:and|or)(?![A-Za-z0-9_]))
    |\?
    |(?:keys|length|not|true|false|null)(?![A-Za-z0-9_])""",
    re.VERBOSE,
)


def _simple_jq(program: str) -> bool:
    """Nothing may multiply: select() and map() hold single values, and an operator
    between two pipes or commas has at most one generator to combine."""
    depth = index = generators = 0
    compared = False
    while index < len(program):
        token = JQ_TOKEN.match(program, index)
        if token is None or (depth and token.lastgroup in ("each", "comma")):
            return False
        depth += {"open": 1, "close": -1}.get(token.lastgroup, 0)
        if token.lastgroup in ("pipe", "comma") and not depth:
            generators, compared = 0, False
        generators += token.lastgroup == "each"
        compared = compared or (token.lastgroup == "operator" and not depth)
        if compared and generators > 1:
            return False
        index = token.end()
    return depth == 0


def _jq_files(args: list[str]) -> list[str] | None:
    index = 0
    while index < len(args) and args[index].startswith("-"):
        arg = args[index]
        if arg == "--indent":
            index += 2
        elif arg in (
            "--raw-output", "--compact-output", "--slurp", "--sort-keys", "--tab",
            "--null-input", "--raw-input", "--exit-status", "--join-output",
        ) or re.fullmatch(r"-[CMRSacejnrs]+", arg):
            index += 1
        else:
            return None
    if index >= len(args) or not _simple_jq(args[index]):
        return None
    files = args[index + 1 :]
    if any(item.startswith("-") for item in files):
        return None
    return files


def _find_paths(args: list[str]) -> list[str] | None:
    index = 0
    while index < len(args) and not args[index].startswith(("-", "!", "(")):
        index += 1
    paths = args[:index]
    rest = iter(args[index:])
    for arg in rest:
        if arg in ("-empty", "-not", "!", "-o", "-a", "-and", "-or", "-print", "-print0",
                   "-prune", "(", ")"):
            continue
        if arg not in ("-name", "-iname", "-path", "-ipath", "-regex", "-iregex", "-type",
                       "-maxdepth", "-mindepth", "-size", "-mtime", "-mmin", "-newer"):
            return None
        value = next(rest, None)
        if value is None:
            return None
        if arg == "-newer":
            paths.append(value)
    return paths


def _heavy_pattern(args: list[str]) -> bool:
    """Regex engines copy repeated expressions, so stacked or grouped repetition can take gigabytes."""
    if sum(len(re.findall(r"[*+?{]", arg)) for arg in args) > REPETITIONS:
        return True
    # GNU engines read "\," as a comma and "\0" as a digit inside a bound.
    if any(re.search(r"\{[0-9,]*\\[0,]", arg) for arg in args):
        return True
    if any(int(bound) > 255 for arg in args for pair in re.findall(r"\{([0-9]*),?([0-9]*)", arg) for bound in pair if bound):
        return True
    return any(
        len(re.findall(r"\{[0-9,]", arg)) > 1
        or len(re.findall(r"\)\\?\+", arg)) > 1
        or re.search(r"\)\\?\{[0-9,]|[*+?}]\\?[+{]|\\[1-9]", arg)
        or re.search(r"%[-+ _0^#]*[0-9]{4,}", arg)
        for arg in args
    )


def _repository(base: str) -> bool:
    marker = os.path.join(base, ".git")
    return os.path.isfile(marker) or os.path.isfile(os.path.join(marker, "HEAD"))


def _enclosing_repository(directory: str) -> str | None:
    current = os.path.realpath(directory)
    while not _repository(current):
        if os.path.dirname(current) == current:
            return None
        current = os.path.dirname(current)
    return current


def _inside_repository(operand: str, bases: list[str]) -> bool:
    # git collapses ".." textually, so realpath cannot say where it will decide the path is.
    if operand.startswith("/") or ".." in operand.split("/"):
        return False
    # Each place the command may run must keep the operand in its own repository.
    for base in bases:
        root = _enclosing_repository(base)
        if root is None:
            return False
        real = os.path.realpath(os.path.join(base, operand))
        if real != root and not real.startswith(root + os.sep):
            return False
    return bool(bases)


def _git_allowed(args: list[str], bases: list[str]) -> bool:
    if args[:1] == ["--no-pager"]:
        args = args[1:]
    if not args or args[0] not in GIT:
        return False
    name = args[0]
    if _heavy_pattern(args):
        return False
    flags, values, long, equals, numeric = GIT[name]
    attached = ATTACHED.get(name, "")
    operands: list[str] = []
    seen: set[str] = set()
    paths_only = False
    rest = iter(args[1:])
    for arg in rest:
        if paths_only or arg == "-" or not arg.startswith("-"):
            operands.append(arg)
        elif arg == "--":
            paths_only = True
        elif arg in long or (numeric and re.fullmatch(r"-[0-9]{1,9}", arg)):
            continue
        elif arg.startswith("--"):
            option, separator, value = arg.partition("=")
            if not separator or option not in equals:
                return False
            # %G makes git run gpg or ssh-keygen.
            # Padding and wrapping widths are allocated up front.
            if option in ("--format", "--pretty") and re.search(r"%[-+ ]?G|\([^)]*[0-9]{4}", value):
                return False
        elif arg[1] in attached and re.fullmatch(r"[0-9]*%?", arg[2:]):
            continue
        elif arg[1] in values:
            # A value flag stands first in its word, so no other letter can claim it.
            value = arg[2:] or next(rest, None)
            if value is None or not re.fullmatch(values[arg[1]], value):
                return False
            seen.add(arg[1])
        elif any(letter not in flags for letter in arg[1:]):
            return False
    if name == "grep" and "e" not in seen:
        operands = operands[1:]
    for operand in operands:
        # git expands globs, backslash escapes and ":(magic)" into files not spelled here.
        if operand.startswith(":") or any(char in operand for char in "*?[\\"):
            return False
        # "rev^{/a:b}:path" and "a:x..b:y" hide which part is the path.
        if operand.count(":") > 1 or (":" in operand and ("{" in operand or ".." in operand)):
            return False
        if not _safe_path(operand, bases):
            return False
        if ":" in operand and not _safe_path(operand.split(":", 1)[1] or ".", bases):
            return False
        # Outside the repository "git diff" is --no-index and reads whole directories.
        if name == "diff" and not _inside_repository(operand, bases):
            return False
    return True


def _allowed(words: list[str], bases: list[str]) -> bool:
    name, args = words[0], words[1:]
    if "/" in name:
        directory, _, name = name.rpartition("/")
        if directory not in ("/bin", "/usr/bin"):
            return False
    if name == "echo":
        return len(args) <= 64 and not any(re.fullmatch(r"-[neE]+", a) or "\\" in a for a in args)
    if name == "git":
        return _git_allowed(args, bases)
    if name == "sed":
        if len(args) < 2 or args[0] != "-n":
            return False
        if not re.fullmatch(r"[0-9]{1,9}(,[0-9]{1,9})?p", args[1]):
            return False
        files = None if any(arg.startswith("-") for arg in args[2:]) else args[2:]
    elif name == "jq":
        files = _jq_files(args)
    elif name == "find":
        files = None if _heavy_pattern(args) else _find_paths(args)
    elif name in OPTIONS:
        if name == "grep" and _heavy_pattern(args):
            return False
        parsed = _split(args, name)
        if parsed is None:
            return False
        files, seen = parsed
        if name == "grep" and "e" not in seen:
            files = files[1:]
        # BSD tail reads "+1f" as "follow", not as a file.
        if name == "tail" and any(item.startswith("+") for item in files):
            return False
        # uniq's second operand is an output file.
        if name == "uniq" and len(files) > 1:
            return False
    else:
        return False
    return files is not None and all(_safe_path(path, bases) for path in files)


def _project_dirs(cwd: object) -> list[str]:
    """Where the code may run: context-mode uses the project's git top level, not the session cwd."""
    found: list[str] = []
    for start in (os.environ.get("CLAUDE_PROJECT_DIR"), cwd):
        if not isinstance(start, str) or not os.path.isabs(start):
            continue
        found.append(start)
        current = start
        while os.path.dirname(current) != current:
            if os.path.exists(os.path.join(current, ".git")):
                found.append(current)
                break
            current = os.path.dirname(current)
    return found


def is_read_only_shell(code: str, cwd: object = None) -> bool:
    try:
        commands = parse_commands(code)
        if len(commands) > COMMAND_LIMIT:
            return False
        # Counted across the pipeline, since one jq can feed the next.
        if sum(w.count(",") for words in commands if words[0].rpartition("/")[2] == "jq" for w in words) > JQ_COMMAS:
            return False
        bases = _project_dirs(cwd)
        changes_directory = any(command[0] == "cd" for command in commands)
        for words in commands:
            if words[0] == "cd":
                if len(words) != 2 or words[1].startswith("-") or not _safe_path(words[1], bases):
                    return False
                # Keep the old directories too: a failed cd leaves the next command there.
                target = words[1]
                moved = [target] if target.startswith("/") else [os.path.join(b, target) for b in bases]
                # The shell's cd collapses ".." textually; the kernel follows the link first.
                bases += moved + [os.path.normpath(path) for path in moved]
            # "cd repo && git log" would be "git -C", and a foreign repo's config can run programs.
            elif changes_directory and words[0].rpartition("/")[2] == "git":
                return False
            elif not _allowed(words, bases):
                return False
        return True
    except (UnsafeShell, OSError, ValueError):
        return False


SANDBOX_EXEC = "/usr/bin/sandbox-exec"
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "context_mode_sandbox.py")
# As a first line, asks the user to run the call without the sandbox.
NO_SANDBOX = "# no-sandbox"

READERS = set(OPTIONS) | {
    "[", "[[", ":", "awk", "basename", "break", "cd", "column", "comm", "continue", "date", "diff",
    "dirname", "du", "echo", "exit", "false", "file", "find", "fold", "git", "jq", "md5", "nl",
    "paste", "printf", "pwd", "read", "readlink", "realpath", "rev", "rg", "sed", "seq", "set",
    "stat", "tac", "test", "tr", "true",
}
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}", "time"}
GIT_READS = set(GIT) | {
    "cat-file", "check-ignore", "describe", "diff-tree", "for-each-ref", "ls-tree", "merge-base",
    "name-rev", "reflog", "rev-list", "shortlog", "show-ref",
}
# Subcommands that also write are approved only in these forms.
GIT_LISTINGS = {
    "branch": {"-a", "-r", "-v", "-vv", "--all", "--remotes", "--show-current", "--verbose"},
    "remote": {"-v", "--verbose"},
}
# Variables that make a later command run a program.
RISKY_NAME = r"(GIT_\w*|\w*PAGER|PATH|HOME|XDG_CONFIG_HOME|DYLD_\w*|RIPGREP_CONFIG_PATH|BASH_ENV|ENV)"
RISKY_ASSIGNMENT = RISKY_NAME + "="
# The same names assigned without "NAME=". This reads the text itself, so it also sees inside "$( )".
RISKY_BINDING = (
    rf"\bfor\s+{RISKY_NAME}\b"
    rf"|\bread\b[^\n;|&<>)]*(?<![$\w{{/.-]){RISKY_NAME}(?![\w/.-])"
    rf"|\bprintf\s+-v\s*{RISKY_NAME}\b"
    rf"|\$\{{{RISKY_NAME}:?="
    rf"|\$\(\([^)]*\b{RISKY_NAME}\s*=(?!=)"
)
# A command name, not part of a file name such as ".git".
GIT_WORD = r"(?<![\w.-])git(?![\w./-])"
AWK_WORD = r"(?<![\w.-])awk(?![\w./-])"
AWK_STRING = r'"(?:\\.|[^"\\\n])*"'
# Arguments that write, or run another program.
RISKY_ARGUMENTS = {
    # Only -F and -v: other options can load a program the awk check below cannot see.
    "awk": r"-(?![Fv]|-?$).*",
    "find": r"-(delete|exec|execdir|ok|okdir|fls|fprint.*)",
    # git accepts an abbreviated long option.
    "git": r"-[A-Za-z]*O.*|--op[a-z-]*(=.*)?|--ext(-d[a-z]*)?(=.*)?|--textc[a-z]*",
    "rg": r"--(pre|hostname-bin)(=.*)?",
    "sed": r"-[A-Za-z]*i.*|--in-place.*",
    "sort": r"-[A-Za-z]*o.*|--output.*",
}
# Obvious writes, network and subprocesses, and the ways to make a raw system call:
# the sandbox cannot stop one of those from reading another process's environment.
PYTHON_PROMPTS = re.compile(
    r"""subprocess|ctypes|cffi|psutil|importlib|multiprocessing|__import__
    |(?<!\w)_?(?:socket|socketserver|urllib3?|requests|httpx|http\.client|ftplib|smtplib|webbrowser|runpy)(?!\w)
    |\bsys\s*\.\s*path\b|\b(?:eval|exec)\s*\(|\bpty\b
    |\bfrom\s+os\s+import\b(?![ \t]+path[ \t]*(?:$|[;\n\#]))
    |\bimport\s+os\s+as\b
    |\bos\s*\.\s*(?:system|popen|exec\w*|spawn\w*|posix_spawn\w*|fork\w*|remove\w*|unlink|rmdir
        |rename\w*|replace|makedirs|mkdir|chmod|chown|symlink|link|truncate|kill\w*|putenv)\b
    |\bshutil\s*\.\s*(?:rmtree|copy\w*|move|make_archive|unpack_archive|chown)\b
    |\.(?:write_text|write_bytes|unlink|rmdir|mkdir|touch|symlink_to|hardlink_to|rmtree)\s*\(
    |\bopen\s*\([^\n]*,\s*(?:mode\s*=\s*)?["'](?:[rbt]*[wax]|r[bt]*\+)[bt+]*["']
    |\.open\s*\(\s*(?:mode\s*=\s*)?["'](?:[rbt]*[wax]|r[bt]*\+)[bt+]*["']""",
    re.VERBOSE,
)


def _sandbox_available() -> bool:
    return sys.platform == "darwin" and os.access(SANDBOX_EXEC, os.X_OK)


# Arithmetic and parameter expansions simple enough to skip: no quotes, parentheses or newlines.
EXPANSION = re.compile(r"\$\(\([\w \t$+*/%<>=!&|^~?:,.-]*\)\)|\$\{[\w \t$#!@*?:%/.,=+^\[\]-]*\}")


def _plain(text: str) -> str:
    """Quoted text with anything that could end a word or a command replaced by "_"."""
    return re.sub(r"[^A-Za-z0-9_=./-]", "_", text)


def _skeletons(code: str, comments: list[tuple[int, int]] | None = None) -> list[str] | None:
    """The code and each $( ) in it, with quotes removed and quoted punctuation replaced by "_".

    This finds command names to route on. It is not a shell parser, and does not
    need to be one: the sandbox is what stops a write.
    """
    finished: list[str] = []
    # [text so far, inside double quotes, parenthesis depth]
    stack: list[list] = [[[], False, 0]]
    i = 0
    while i < len(code):
        frame = stack[-1]
        out, quoted, depth = frame
        char = code[i]
        if char == "\\":
            if code[i + 1 : i + 2] != "\n":
                out.append(_plain(code[i + 1 : i + 2]))
            i += 2
            continue
        if char == "`":
            return None
        if code.startswith(("$((", "${"), i):
            expansion = EXPANSION.match(code, i)
            if expansion is None:
                return None
            out.append("_")
            i = expansion.end()
            continue
        if code.startswith("$(", i):
            out.append("_")
            stack.append([[], False, 0])
            i += 2
            continue
        if char == '"':
            frame[1] = not quoted
        elif quoted:
            out.append(_plain(char))
        elif code.startswith("$'", i):
            return None
        elif char == "'":
            end = code.find("'", i + 1)
            if end < 0:
                return None
            out.append(_plain(code[i + 1 : end]))
            i = end
        # After an escaped space, "#" is part of a word.
        elif char == "#" and (i == 0 or code[i - 1] in " \t\n;&|(") and code[i - 2 : i - 1] != "\\":
            end = code.find("\n", i)
            end = len(code) if end < 0 else end
            if comments is not None:
                comments.append((i, end))
            i = end
            continue
        elif code.startswith(("<(", ">("), i):
            return None
        elif char == "(":
            # "name()" defines a function, which can call itself without end.
            if code[i + 1 :].lstrip().startswith(")"):
                return None
            frame[2] += 1
            out.append("\n")
        elif char == ")" and not depth and len(stack) > 1:
            finished.append("".join(stack.pop()[0]))
        elif char == ")":
            frame[2] = max(0, depth - 1)
            out.append("\n")
        else:
            out.append(char)
        i += 1
    if len(stack) != 1 or stack[0][1]:
        return None
    return finished + ["".join(stack[0][0])]


def _git_routes(args: list[str]) -> bool:
    while args[:1] == ["--no-pager"] or args[:1] == ["-C"]:
        args = args[1:] if args[0] == "--no-pager" else args[2:]
    if not args:
        return False
    name, rest = args[0], args[1:]
    if name in GIT_LISTINGS:
        return set(rest) <= GIT_LISTINGS[name]
    if name in ("stash", "worktree"):
        return rest[:1] == ["list"] or (name == "stash" and rest[:1] == ["show"])
    return name in GIT_READS


def _routes_shell(code: str) -> bool:
    skeletons = _skeletons(code)
    if skeletons is None:
        return False
    for text in skeletons:
        # "for x do cmd" has no list, so cmd is in the same segment as the header.
        # Only where a command can start: elsewhere "for" is a value or an argument.
        text = re.sub(r"(?m)(^|[;&|\n])([ \t]*)for[ \t]+\w+[ \t]+do\b", r"\1\2do", text)
        # Duplicating a descriptor and discarding output write no file.
        text = re.sub(r"[0-9]*>&[0-9]|(?:[0-9]+|&)?>{1,2}[ \t]*/dev/null(?![^ \t\n;&|<>])", " ", text)
        # A lone "&" starts a background job.
        if ">" in text or "<<" in text or re.search(r"(?<![&|<])&(?![&>])", text):
            return False
        for segment in re.split(r"[;&|\n]+", re.sub(r"<[ \t]*[^ \t\n;&|<>]*", " ", text)):
            words = segment.split()
            while words and (words[0] in KEYWORDS or re.match(r"[A-Za-z_]\w*=", words[0])):
                if re.match(RISKY_ASSIGNMENT, words[0]):
                    return False
                words = words[1:]
            if not words or (words[0] == "for" and words[2:3] in ([], ["in"])):
                continue
            directory, _, name = words[0].rpartition("/")
            if (directory and directory not in ("/bin", "/usr/bin")) or (name or "[") not in READERS:
                return False
            if name == "git" and not _git_routes(words[1:]):
                return False
            # "set -k" makes every later "NAME=value" word an assignment.
            options = words[1 : words.index("--") if "--" in words else len(words)]
            if name == "set" and any(re.fullmatch(r"-[A-Za-z]*k[A-Za-z]*|keyword|.*\$.*", word) for word in options):
                return False
            # A brace, glob or variable can spell the name of the variable being set.
            binds = name == "read" or (name == "printf" and words[1:2] and words[1].startswith("-v"))
            targets = words[1:] if name == "read" else words[1:3]
            if binds and any(re.search(r"[{\[*?]", word) for word in targets):
                return False
            risky = RISKY_ARGUMENTS.get(name)
            if risky and any(re.fullmatch(risky, word) for word in words[1:]):
                return False
    return True


def _plain_text(code: str) -> str:
    """As the shell passes it on: a continued line joined, quotes and backslashes removed."""
    # Escapes are read in pairs: after "\\\\", a newline still ends the command.
    return re.sub(r"""\\(\n)|\\(.)|['"]""", lambda match: match[2] or "", code)


def _commands(code: str) -> tuple[str, list[str]] | None:
    """The code without comments and its words as the shell would unquote them, or None to prompt."""
    comments: list[tuple[int, int]] = []
    if _skeletons(code, comments) is None:
        return None
    for start, end in reversed(comments):
        code = code[:start] + code[end:]
    code = re.sub(r"(?<!\\)((?:\\\\)*)\\\n", r"\1", code)
    lexer = shlex.shlex(code, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return code, list(lexer)
    except ValueError:
        return None


def _binds_risky_name(code: str, words: list[str]) -> bool:
    """Whether a variable that makes a command run a program is set without "NAME="."""
    if re.search(RISKY_BINDING, _plain_text(code)):
        return True
    # A target held in a variable cannot be known here.
    if re.search(r"""\bread\b(?:[ \t]+-\w+)*[ \t]+"?\$""", code):
        return True
    # After "set -k" a trailing word is an assignment; this one injects a library.
    if any(re.match(r"DYLD_\w*=", word) for word in words):
        return True
    named = any(re.fullmatch(RISKY_NAME, word) for word in words)
    if named and "read" in words:
        return True
    for command, first, second in zip(words, words[1:] + [""], words[2:] + ["", ""]):
        if command == "for" and re.fullmatch(RISKY_NAME, first):
            return True
        if command == "printf" and first.startswith("-v"):
            target = first[2:] or second
            if "$" in target or re.fullmatch(RISKY_NAME, target):
                return True
    return False


def _awk_runs_a_program(code: str, words: list[str]) -> bool:
    """Whether awk may run a program: system(), getline or an output pipe."""
    # An unquoted variable can turn into an option that loads a program.
    if re.search(r"""\bawk\b[^\n;|&'"]*(?<![\\\w=])\$[{\w]""", code):
        return True
    # Quotes nested in a quoted "$( )" split the program into words that cannot be checked.
    if re.search(r'"[^"\n]*\$\([^)"\n]*\bawk\b[^)\n]*"', code):
        return True
    for word in words:
        if re.search(r"\bsystem\s*\(|\bgetline\b", word):
            return True
        # Inside "$( )" the word is shell text around the program, so no string can be skipped.
        if "$(" in word and re.search(r"\bprintf?\b", word) and "|" in word.replace("||", ""):
            return True
        if re.search(r"\bprintf?\b", word):
            # A "|" inside a string is text. With a regex literal, strings cannot be told apart.
            program = word if "/" in word else re.sub(AWK_STRING, "", word)
            if "|" in program.replace("||", ""):
                return True
    return False


def _names_credential(code: str) -> bool:
    """Whether git code may name a credential, which git reads from objects the sandbox cannot see."""
    plain = _plain_text(code)
    # "HEAD:.e$x" names a file that cannot be known here.
    if re.search(r":[^\s:]*(?:\$|\{[^\s}]*[,.])", plain):
        return True
    # "p=HEAD:.e" holds a rev:path that a later word can finish.
    if re.search(r"""(?:^|[;&|\s(])[A-Za-z_]\w*=["']?[\w./^~-]+:""", code):
        return True
    if any(folder in plain.lower() for folder in SECRET_FOLDERS):
        return True
    texts = (code, plain)
    return any(_credential(word) for text in texts for word in re.split(r"""[\s'"`;|&()<>=:{},\[\]]+""", text))


def _sandboxed_input(request: dict) -> dict | None:
    """The tool input rewritten to run in the sandbox, or None to prompt."""
    params = request.get("tool_input")
    if not isinstance(params, dict):
        return None
    language = params.get("language")
    code = _request_code(params, {"file"})
    if code is None or language not in ("shell", "python") or "\0" in code:
        return None
    first = code.lstrip("\n").split("\n", 1)[0]
    if first.strip() == NO_SANDBOX:
        return None
    if "file" in params:
        path = params["file"]
        if not isinstance(path, str) or not _safe_path(path, _project_dirs(request.get("cwd"))):
            return None
    if language == "shell":
        parsed = _commands(code)
        if parsed is None:
            return None
        bare, words = parsed
        # These read the text itself: a command the routing missed cannot switch them off.
        # Both forms, as joining lines or removing quotes can each hide or reveal a word.
        texts = (code, _plain_text(bare))
        if _binds_risky_name(bare, words):
            return None
        if any(re.search(AWK_WORD, t) for t in texts) and _awk_runs_a_program(bare, words):
            return None
        if any(re.search(GIT_WORD, t) for t in texts) and _names_credential(code):
            return None
        if not _routes_shell(code):
            return None
    if language == "python" and PYTHON_PROMPTS.search(code):
        return None
    runner = " ".join(shlex.quote(part) for part in (sys.executable, "-I", RUNNER, language))
    label = "".join(char for char in first if char.isprintable())[:120]
    return dict(params, language="shell", code=f"# {label}\n{runner} {shlex.quote(code)}")


def decide(request: object) -> dict | None:
    """The PermissionRequest decision, or None to leave the prompt to the user."""
    if (
        not _sandbox_available()
        or not isinstance(request, dict)
        or request.get("tool_name") != TOOL
    ):
        return {"behavior": "allow"} if approves(request) else None
    if request.get("hook_event_name") != "PermissionRequest":
        return None
    updated = _sandboxed_input(request)
    return None if updated is None else {"behavior": "allow", "updatedInput": updated}


def _request_code(params: dict, extra_fields: set[str]) -> str | None:
    """The code of a well-formed ctx_execute input, or None."""
    fields = {"language", "code", "intent", "timeoutMs", "summary", "background"}
    if set(params) - fields - extra_fields:
        return None
    code = params.get("code")
    if not isinstance(code, str) or not code or len(code.encode("utf-8")) > CODE_LIMIT:
        return None
    if "intent" in params and not isinstance(params["intent"], str):
        return None
    if "summary" in params and type(params["summary"]) is not bool:
        return None
    if "background" in params and params["background"] is not False:
        return None
    if "timeoutMs" in params and (
        type(params["timeoutMs"]) is not int or not 1 <= params["timeoutMs"] <= 600000
    ):
        return None
    return code


def approves(request: object) -> bool:
    """Whether the classifier alone, with no sandbox, may approve the call."""
    if not isinstance(request, dict):
        return False
    if request.get("hook_event_name") != "PermissionRequest":
        return False
    tool = request.get("tool_name")
    params = request.get("tool_input")
    if tool in READ_ONLY_TOOLS:
        return isinstance(params, dict)
    if tool != TOOL or not isinstance(params, dict) or params.get("language") != "shell":
        return False
    code = _request_code(params, set())
    return code is not None and is_read_only_shell(code, request.get("cwd"))


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("invalid constant")


def main() -> int:
    if os.environ.get(OPT_IN) != "1" or sys.platform not in {"darwin", "linux"}:
        return 0
    try:
        raw = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
        if len(raw) > REQUEST_LIMIT:
            return 0
        request = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        decision = decide(request)
        if decision is not None:
            output = {"hookEventName": "PermissionRequest", "decision": decision}
            print(json.dumps({"hookSpecificOutput": output}, separators=(",", ":")))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
