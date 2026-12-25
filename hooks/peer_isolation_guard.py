#!/usr/bin/env python3
"""PreToolUse hook: keep the peer reviewer away from what the author's session knows.

It prevents bias, not attack: Bash matching in particular is best effort.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

AGENT_TYPES = {"peer-reviewer", "swe-workbench:peer-reviewer"}
REASON = "peer-reviewer reviews from the pull request alone: memory, plans and transcripts are off limits."
AUTHOR_COMMANDS = {"swe-workbench-memory", "swe-workbench-handoff"}
AUTHOR_SKILLS = {f"{prefix}{name}" for prefix in ("", "swe-workbench:") for name in ("memory", "handoff")}
WRAPPERS = {"env", "command", "exec", "time", "timeout", "nohup", "xargs", "bash", "sh", "zsh", "python", "python3"}
SEARCHERS = {"grep", "rg"}


def _real(path: str) -> str:
    # Lowercased because the default macOS filesystem ignores case.
    return os.path.realpath(path).lower()


def _within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _config_dir() -> str:
    return os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")


def _state_dir(name: str, override_variable: str) -> str:
    override = os.environ.get(override_variable)
    if override:
        return os.path.expanduser(override)
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return os.path.join(state, "swe-workbench", name)


def _protected() -> list[str]:
    config = _config_dir()
    pi = str(Path.home() / ".pi" / "agent")
    return [
        _real(path)
        for path in (
            os.path.join(config, "projects"),
            os.path.join(config, "agent-memory"),
            os.path.join(config, "plans"),
            os.path.join(config, "CLAUDE.md"),
            os.path.join(config, "history.jsonl"),
            os.path.join(pi, "sessions"),
            os.path.join(pi, "plans"),
            _state_dir("memory", "SWE_WORKBENCH_MEMORY_STATE_DIR"),
            _state_dir("handoff", "SWE_WORKBENCH_HANDOFF_STATE_DIR"),
        )
    ]


def _denied_path(path: str, session: str, search: bool = False) -> bool:
    real = _real(path)
    projects = _real(os.path.join(_config_dir(), "projects"))
    if _within(real, projects):
        # <project>/<session>/tool-results holds this session's saved output, which the
        # reviewer shares with the session that dispatched it.
        parts = real[len(projects) :].strip(os.sep).split(os.sep)
        return not (len(parts) > 2 and parts[1] == session.lower() and parts[2] == "tool-results")
    if re.search(r"/\.claude/agent-memory(-local)?(/|$)", real):
        return True
    protected = _protected()
    if any(_within(real, item) for item in protected):
        return True
    if not search:
        return False
    # A search from above would walk into them.
    nested = [os.path.join(path, name) for name in ("agent-memory", "agent-memory-local")]
    if os.path.basename(real) == ".claude" and any(os.path.isdir(item) for item in nested):
        return True
    return any(_within(item, real) for item in protected)


def _expand(word: str) -> str:
    known = {"HOME": str(Path.home()), "CLAUDE_CONFIG_DIR": _config_dir(),
             "XDG_STATE_HOME": os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")}
    word = re.sub(r"\$\{?(HOME|CLAUDE_CONFIG_DIR|XDG_STATE_HOME)\}?", lambda m: known[m.group(1)], word)
    return os.path.expanduser(word)


SHELLS = {"bash", "sh", "zsh"}


def _simple_commands(command: str) -> list[list[str]]:
    """Words of each simple command, read in one pass the way a shell splits them."""
    commands: list[list[str]] = [[]]
    word: list[str] | None = None
    heredocs: list[str] = []
    delimiter_next = False
    quote = ""
    i, end = 0, len(command)

    def close_word() -> None:
        nonlocal word, delimiter_next
        if word is not None:
            text = "".join(word)
            if delimiter_next:
                delimiter_next = False
                # A shell runs its heredoc, so those lines stay commands.
                if not (commands[-1] and os.path.basename(commands[-1][0]) in SHELLS):
                    heredocs.append(text)
            else:
                commands[-1].append(text)
            word = None

    while i < end:
        char = command[i]
        if char == "\\" and quote != "'" and i + 1 < end:
            follower = command[i + 1]
            if follower != "\n":
                word = word if word is not None else []
                word.append(follower if not quote or follower in '"\\$`' else char + follower)
            i += 2
            continue
        if quote:
            if char == quote:
                quote = ""
            else:
                word.append(char)
        elif char in "\"'":
            quote = char
            word = word if word is not None else []
        elif char == "#" and word is None:
            newline = command.find("\n", i)
            i = end if newline < 0 else newline
            continue
        elif char in " \t":
            close_word()
        elif command.startswith("<<", i) and not command.startswith("<<<", i):
            close_word()
            delimiter_next = True
            i += 3 if command.startswith("<<-", i) else 2
            continue
        elif char in "<>":
            # A redirect target stays an operand of the command it feeds.
            close_word()
        elif char in ";&|()`\n":
            close_word()
            commands.append([])
            while char == "\n" and heredocs:
                delimiter = heredocs.pop(0)
                while i + 1 < end:
                    newline = command.find("\n", i + 1)
                    newline = end if newline < 0 else newline
                    line, i = command[i + 1 : newline], newline
                    if line.strip() == delimiter:
                        break
        else:
            word = word if word is not None else []
            word.append(char)
        i += 1
    close_word()
    return [item for item in commands if item]


def _denied_command(command: str, cwd: str, session: str) -> bool:
    # A substitution inside double quotes still runs.
    substituted = [w for inner in re.findall(r"\$\(([^()]*)\)", command) for w in _simple_commands(inner)]
    for words in _simple_commands(command) + substituted:
        start = 0
        while start < len(words) - 1 and (
            os.path.basename(words[start]) in WRAPPERS
            or re.fullmatch(r"[A-Za-z_]\w*=.*|-.*|[0-9.]+[smh]?", words[start])
        ):
            start += 1
        program, args = os.path.basename(words[start]), words[start + 1 :]
        if program in AUTHOR_COMMANDS:
            return True
        if program == "cd":
            cwd = os.path.join(cwd, _expand(args[0] if args else "~"))
            continue
        if program == "git" and args[:1] == ["grep"]:
            program, args = "grep", args[1:]
        operands = [arg for arg in args if not arg.startswith("-")]
        # A searched-for string that merely spells a protected path reads nothing.
        if program in SEARCHERS and "-e" not in args:
            operands = operands[1:]
        recursive = program in ("rg", "find", "fd") or any(
            re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*|--recursive", arg) for arg in args
        )
        if recursive and program in ("rg", "find", "fd", "grep") and not operands:
            operands = ["."]
        for word in operands:
            if _denied_path(os.path.normpath(os.path.join(cwd, _expand(word))), session, search=recursive):
                return True
    return False


def denied(tool: str, params: dict, cwd: str, session: str = "") -> bool:
    def absolute(value: str) -> str:
        return os.path.join(cwd, os.path.expanduser(value))

    if tool == "Skill":
        return params.get("skill") in AUTHOR_SKILLS
    if tool == "Bash":
        return _denied_command(params.get("command") or "", cwd, session)
    if tool == "Read":
        return _denied_path(absolute(params.get("file_path") or "."), session)
    if tool == "Grep":
        return _denied_path(absolute(params.get("path") or "."), session, search=True)
    if tool == "Glob":
        pattern = absolute(os.path.join(params.get("path") or ".", params.get("pattern") or ""))
        literal = re.split(r"[*?\[{]", pattern, maxsplit=1)[0]
        root = literal if literal == pattern else os.path.dirname(literal)
        return _denied_path(os.path.normpath(root), session, search=True)
    return False


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if payload.get("agent_type") not in AGENT_TYPES:
            return 0
    except Exception:
        return 0
    try:
        blocked = denied(payload["tool_name"], payload["tool_input"], payload.get("cwd") or os.getcwd(),
                         payload.get("session_id") or "")
    except Exception:
        blocked = True
    if blocked:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": REASON}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
