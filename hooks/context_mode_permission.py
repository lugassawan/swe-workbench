#!/usr/bin/env python3
"""Conservative classifier for context-mode approval.

Every allowed command and flag is listed: one flag missed by a denylist would
permit a write, while one missed here only costs a prompt.
"""

from __future__ import annotations

import json
import os
import re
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
    "application_default_credentials.json", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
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


def approves(request: object) -> bool:
    if not isinstance(request, dict):
        return False
    if request.get("hook_event_name") != "PermissionRequest":
        return False
    tool = request.get("tool_name")
    params = request.get("tool_input")
    if tool in READ_ONLY_TOOLS:
        return isinstance(params, dict)
    if tool != TOOL or not isinstance(params, dict) or set(params) - {
        "language",
        "code",
        "intent",
        "timeoutMs",
        "summary",
        "background",
    }:
        return False
    code = params.get("code")
    if (
        params.get("language") != "shell"
        or not isinstance(code, str)
        or not code
        or len(code.encode("utf-8")) > CODE_LIMIT
    ):
        return False
    if "intent" in params and not isinstance(params["intent"], str):
        return False
    if "summary" in params and type(params["summary"]) is not bool:
        return False
    if "background" in params and params["background"] is not False:
        return False
    if "timeoutMs" in params and (
        type(params["timeoutMs"]) is not int or not 1 <= params["timeoutMs"] <= 600000
    ):
        return False
    return is_read_only_shell(code, request.get("cwd"))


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
        if approves(request):
            print(
                '{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}'
            )
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
