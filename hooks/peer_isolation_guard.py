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


def _real(path: str) -> str:
    # Lowercased because the default macOS filesystem ignores case.
    return os.path.realpath(path).lower()


def _within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _config_dir() -> str:
    return os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")


def _memory_root() -> str:
    override = os.environ.get("SWE_WORKBENCH_MEMORY_STATE_DIR")
    if override:
        return os.path.expanduser(override)
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return os.path.join(state, "swe-workbench", "memory")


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
            _memory_root(),
        )
    ]


def _denied_path(path: str, search: bool = False) -> bool:
    real = _real(path)
    projects = _real(os.path.join(_config_dir(), "projects"))
    if _within(real, projects):
        # Saved tool output, <project>/<session>/tool-results/, is the reviewer's own.
        parts = real[len(projects) :].strip(os.sep).split(os.sep)
        return not (len(parts) > 2 and parts[2] == "tool-results")
    if re.search(r"/\.claude/agent-memory(-local)?(/|$)", real):
        return True
    protected = _protected()
    if any(_within(real, item) for item in protected):
        return True
    # A search from above would walk into them.
    return search and any(_within(item, real) for item in protected)


def _denied_command(command: str) -> bool:
    if re.search(r"(?:^|[;&|(\n]\s*)(?:\S*/)?swe-workbench-memory(?![\w-])", command):
        return True
    home = rf"(?:~|\$HOME|\$\{{HOME\}}|{re.escape(str(Path.home()))})"
    for match in re.finditer(rf"{home}/(\.claude|\.pi/agent|\.local/state/swe-workbench/memory)([^\s'\";|&)]*)", command):
        base, rest = match.group(1), match.group(2)
        if base == ".local/state/swe-workbench/memory":
            return True
        first = rest.strip("/").split("/")[0]
        if base == ".pi/agent":
            if first in ("", "sessions", "plans"):
                return True
        elif first == "projects":
            if "/tool-results/" not in rest or "/memory" in rest or ".." in rest:
                return True
        elif first in ("", "agent-memory", "plans", "CLAUDE.md", "history.jsonl"):
            return True
    return False


def denied(tool: str, params: dict, cwd: str) -> bool:
    def absolute(value: str) -> str:
        return os.path.join(cwd, os.path.expanduser(value))

    if tool == "Skill":
        return params.get("skill") in ("swe-workbench:memory", "memory")
    if tool == "Bash":
        return _denied_command(params.get("command") or "")
    if tool == "Read":
        return _denied_path(absolute(params.get("file_path") or "."))
    if tool == "Grep":
        return _denied_path(absolute(params.get("path") or "."), search=True)
    if tool == "Glob":
        pattern = absolute(os.path.join(params.get("path") or ".", params.get("pattern") or ""))
        literal = re.split(r"[*?\[{]", pattern, maxsplit=1)[0]
        root = literal if literal == pattern else os.path.dirname(literal)
        return _denied_path(os.path.normpath(root), search=True)
    return False


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if payload.get("agent_type") not in AGENT_TYPES:
            return 0
    except Exception:
        return 0
    try:
        blocked = denied(payload["tool_name"], payload["tool_input"], payload.get("cwd") or os.getcwd())
    except Exception:
        blocked = True
    if blocked:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": REASON}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
