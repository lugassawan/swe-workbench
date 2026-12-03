#!/usr/bin/env python3
"""Conservative classifier for context-mode shell approval."""

from __future__ import annotations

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


def _path(value: str, *, absolute: bool = False) -> bool:
    return (
        bool(value)
        and len(value) <= 1024
        and all(32 <= ord(char) <= 126 for char in value)
        and (value.startswith("/") if absolute else not value.startswith(("-", "+")))
    )


def _stdout_budget(words: list[str]) -> int | None:
    name, args = words[0], words[1:]
    if name == "cd":
        return 0 if len(args) == 1 and _path(args[0], absolute=True) else None
    if name == "echo":
        if len(args) > 64 or any(arg.startswith("-") or "\\" in arg for arg in args):
            return None
        return sum(len(arg.encode("utf-8")) for arg in args) + max(len(args) - 1, 0) + 1
    if name != "/usr/bin/head":
        return None
    if len(args) == 3 and args[0] == "-c":
        count, filename = args[1:]
    elif len(args) == 2 and args[0].startswith("-c"):
        count, filename = args[0][2:], args[1]
    else:
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,4}", count) or not _path(filename):
        return None
    n = int(count)
    return n if n <= 65536 else None


def is_read_only_command(words: list[str]) -> bool:
    return _stdout_budget(words) is not None


def is_read_only_shell(code: str) -> bool:
    try:
        commands = parse_commands(code)
        if len(commands) > 8:
            return False
        budgets = [_stdout_budget(command) for command in commands]
        return all(budget is not None for budget in budgets) and sum(budgets) <= 65536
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
