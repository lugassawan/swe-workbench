#!/usr/bin/env python3
"""Conservative classifier for context-mode shell approval."""

import json
import os
import re
import sys

TOOL = "mcp__plugin_context-mode_context-mode__ctx_execute"
OPT_IN = "SWE_WORKBENCH_CONTEXT_MODE_READONLY"
REQUEST_LIMIT = 256 * 1024
CODE_LIMIT = 64 * 1024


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
        elif char in "$`\\<>(){}*?[~":
            raise UnsafeShell
        elif char == "#" and not started:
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


def _filenames(args: list[str]) -> bool:
    return all(arg and not arg.startswith("-") for arg in args)


def _flags(args: list[str], allowed: str) -> tuple[list[str], bool]:
    index = 0
    while index < len(args) and args[index].startswith("-"):
        arg = args[index]
        if len(arg) < 2 or not all(char in allowed for char in arg[1:]):
            return args, False
        index += 1
    return args[index:], True


def _grep(args: list[str]) -> bool:
    index = 0
    while index < len(args) and args[index].startswith("-"):
        arg = args[index]
        if arg == "--":
            index += 1
            break
        if len(arg) < 2 or not all(char in "EFivnclqrhHsxw" for char in arg[1:]):
            return False
        index += 1
    return (
        index < len(args)
        and bool(args[index])
        and not args[index].startswith("-")
        and _filenames(args[index + 1 :])
    )


def _head_tail(args: list[str]) -> bool:
    index = 0
    if args and args[0].startswith("-"):
        option = args[0]
        if option in {"-n", "-c"}:
            if len(args) < 2 or not re.fullmatch(r"[0-9]+", args[1]):
                return False
            index = 2
        elif re.fullmatch(r"-(?:[nc])?[0-9]+", option):
            index = 1
        else:
            return False
    return _filenames(args[index:])


def _cut(args: list[str]) -> bool:
    mode = None
    delimiter = False
    suppress = False
    index = 0
    while index < len(args) and args[index].startswith("-"):
        option = args[index]
        if option == "-s":
            if suppress:
                return False
            suppress = True
            index += 1
            continue
        if len(option) < 2 or option[1] not in "bcfd":
            return False
        flag = option[1]
        value = option[2:]
        if not value:
            index += 1
            if index >= len(args):
                return False
            value = args[index]
        if flag == "d":
            if delimiter or len(value) != 1 or not value.isprintable():
                return False
            delimiter = True
        else:
            if mode is not None:
                return False
            mode = flag
            if not re.fullmatch(
                r"(?:[1-9][0-9]*(?:-[1-9][0-9]*)?|-[1-9][0-9]*|[1-9][0-9]*-)(?:,(?:[1-9][0-9]*(?:-[1-9][0-9]*)?|-[1-9][0-9]*|[1-9][0-9]*-))*",
                value,
            ):
                return False
        index += 1
    return (
        mode is not None
        and (mode == "f" or not (delimiter or suppress))
        and _filenames(args[index:])
    )


def is_read_only_command(words: list[str]) -> bool:
    name, args = words[0], words[1:]
    if name == "cd":
        return len(args) == 1 and args[0].startswith("/")
    if name == "echo":
        return all(not arg.startswith("-") and "\\" not in arg for arg in args)
    if name == "/usr/bin/grep":
        return _grep(args)
    if name == "/usr/bin/sed":
        return (
            len(args) >= 2
            and args[0] == "-n"
            and re.fullmatch(r"[0-9]+(?:,[0-9]+)?p", args[1]) is not None
            and _filenames(args[2:])
        )
    if name in {"/usr/bin/head", "/usr/bin/tail"}:
        return _head_tail(args)
    if name == "/usr/bin/cut":
        return _cut(args)
    if name in {"/usr/bin/wc", "/bin/ls", "/usr/bin/ls"}:
        allowed = "clw" if name.endswith("/wc") else "aAlhdF"
        filenames, valid = _flags(args, allowed)
        return valid and _filenames(filenames)
    return False


def is_read_only_shell(code: str) -> bool:
    try:
        return all(is_read_only_command(command) for command in parse_commands(code))
    except UnsafeShell:
        return False


def approves(request: object) -> bool:
    if not isinstance(request, dict):
        return False
    if (
        request.get("hook_event_name") != "PermissionRequest"
        or request.get("permission_mode") != "plan"
        or request.get("tool_name") != TOOL
    ):
        return False
    params = request.get("tool_input")
    if not isinstance(params, dict) or set(params) - {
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
    return is_read_only_shell(code)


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
