import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV

ROOT = Path(__file__).parent.parent
GUARD = ROOT / "hooks" / "peer_isolation_guard.py"


@pytest.fixture
def home(tmp_path):
    for folder in (".claude/projects/slug/memory", ".claude/projects/slug/s1/tool-results",
                   ".claude/agent-memory", ".claude/plans", ".local/state/swe-workbench/memory",
                   "repo/src", "repo/.claude/agent-memory"):
        (tmp_path / folder).mkdir(parents=True)
    return tmp_path


def run(home, tool, tool_input, agent="swe-workbench:peer-reviewer"):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
               "cwd": str(home / "repo"), "session_id": "s1"}
    if agent is not None:
        payload["agent_type"] = agent
    env = {k: v for k, v in _CLEAN_ENV.items()
           if k not in ("CLAUDE_CONFIG_DIR", "XDG_STATE_HOME", "SWE_WORKBENCH_MEMORY_STATE_DIR",
                        "SWE_WORKBENCH_HANDOFF_STATE_DIR")}
    result = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(payload), text=True,
                            capture_output=True, env={**env, "HOME": str(home)}, check=True)
    if not result.stdout:
        return False
    return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


DENIED = [
    ("Read", {"file_path": "{home}/.claude/projects/slug/memory/MEMORY.md"}),
    ("Read", {"file_path": "{home}/.claude/projects/slug/s1.jsonl"}),
    ("Read", {"file_path": "{home}/.claude/projects/slug/s1/subagents/a.jsonl"}),
    ("Read", {"file_path": "{home}/.claude/projects/slug/s1/tool-results/../../memory/a.md"}),
    ("Read", {"file_path": "{home}/.CLAUDE/plans/p.md"}),
    ("Read", {"file_path": "{home}/.claude/CLAUDE.md"}),
    ("Read", {"file_path": "{home}/.claude/agent-memory/reviewer/MEMORY.md"}),
    ("Read", {"file_path": "{home}/repo/.claude/agent-memory-local/x.md"}),
    ("Read", {"file_path": "{home}/.local/state/swe-workbench/memory/v1/slug/a.md"}),
    ("Grep", {"pattern": "x", "path": "{home}/.claude"}),
    ("Grep", {"pattern": "x", "path": "{home}"}),
    ("Glob", {"pattern": "{home}/.claude/projects/**/*.md"}),
    ("Glob", {"pattern": "../.claude/plans/*"}),
    ("Bash", {"command": "cat ~/.claude/projects/slug/memory/MEMORY.md"}),
    ("Bash", {"command": 'rg secret "$HOME/.claude"'}),
    ("Bash", {"command": "ls {home}/.claude/plans"}),
    ("Bash", {"command": "git log && swe-workbench-memory render"}),
    ("Skill", {"skill": "swe-workbench:memory"}),
    ("Skill", {"skill": "swe-workbench:handoff"}),
    ("Read", {"file_path": "{home}/.local/state/swe-workbench/handoff/v1/a.json"}),
    ("Read", {"file_path": "{home}/.claude/projects/slug/other/tool-results/t.txt"}),
    ("Grep", {"pattern": "x", "path": "{home}/repo/.claude"}),
    ("Bash", {"command": "cat \"$HOME\"/.claude/CLAUDE.md"}),
    ("Bash", {"command": "cd ~ && cat .claude/CLAUDE.md"}),
    ("Bash", {"command": "cat .claude/agent-memory/x/MEMORY.md"}),
    ("Bash", {"command": "grep -r foo ~"}),
    ("Bash", {"command": "find ~ -name x.md"}),
    ("Bash", {"command": "env swe-workbench-memory list"}),
    ("Bash", {"command": "timeout 5 python3 bin/swe-workbench-handoff list"}),
    ("Bash", {"command": "# check notes\nswe-workbench-memory list"}),
    ("Bash", {"command": "git diff # look\ncat ~/.claude/history.jsonl"}),
    ("Bash", {"command": "echo \"a\nb\"; swe-workbench-memory list"}),
    ("Bash", {"command": "echo \"a\nb\" && cat '{home}/.claude/history.jsonl'"}),
    ("Bash", {"command": "git log && \\\nswe-workbench-memory list"}),
    ("Bash", {"command": "git log && \\\n  swe-workbench-memory list"}),
    ("Bash", {"command": "cat \\\n{home}/.claude/history.jsonl"}),
    ("Bash", {"command": "cat <<A\nit's\nA\nswe-workbench-memory list\ncat <<B\nit's\nB"}),
    ("Bash", {"command": "bash <<EOF\ncat {home}/.claude/history.jsonl\nEOF"}),
    ("Bash", {"command": "cat < {home}/.claude/history.jsonl"}),
    ("Bash", {"command": "<\"$HOME\"/.claude/history.jsonl cat"}),
    ("Bash", {"command": "echo $(<\"$HOME\"/.claude/history.jsonl)"}),
    ("Bash", {"command": "cd ~/.claude && <history.jsonl cat"}),
    ("Bash", {"command": "# note \\\nswe-workbench-memory list"}),
    ("Bash", {"command": "echo \\\\\nswe-workbench-memory list"}),
    ("Bash", {"command": "<{home}/.claude/history.jsonl cat"}),
    ("Bash", {"command": "echo $((1<<2))\nswe-workbench-memory list"}),
    ("Bash", {"command": "echo $'it\\'s'\nswe-workbench-memory list"}),
    ("Bash", {"command": "env bash <<EOF\nswe-workbench-memory list\nEOF"}),
    ("Bash", {"command": "cat <<EOF | sh\nswe-workbench-memory list\nEOF"}),
    ("Bash", {"command": "cat <<EOF\n  EOF\nEOF\nswe-workbench-memory list"}),
    ("Bash", {"command": "echo \"$(echo $(swe-workbench-memory list))\""}),
    ("Bash", {"command": "echo `swe-workbench-memory list`"}),
    ("Bash", {"command": "grep 'a|b' {home}/.claude/history.jsonl"}),
    ("Bash", {"command": "echo \"$(cat {home}/.claude/history.jsonl)\""}),
]

ALLOWED = [
    ("Read", {"file_path": "{home}/repo/src/a.py"}),
    ("Read", {"file_path": "{home}/repo/CLAUDE.md"}),
    ("Read", {"file_path": "{home}/.claude/projects/slug/s1/tool-results/t.txt"}),
    ("Grep", {"pattern": "memory"}),
    ("Grep", {"pattern": "x", "path": "{home}/repo"}),
    ("Glob", {"pattern": "**/*.md"}),
    ("Bash", {"command": "git diff origin/main...HEAD"}),
    ("Bash", {"command": "grep -n swe-workbench-memory bin/README.md"}),
    ("Bash", {"command": "cat ~/.claude/projects/slug/s1/tool-results/t.txt"}),
    ("Skill", {"skill": "swe-workbench:principle-security"}),
    ("Bash", {"command": "git grep -n '~/.claude/plans' -- docs"}),
    ("Bash", {"command": "grep -rn ~/.claude/projects src"}),
    ("Bash", {"command": "rg TODO"}),

    ("Bash", {"command": "cat .claude/settings.json | head -3"}),
]


def _fill(tool_input, home):
    return {key: value.replace("{home}", str(home)) for key, value in tool_input.items()}


@pytest.mark.parametrize("tool,tool_input", DENIED)
def test_peer_is_denied(home, tool, tool_input):
    assert run(home, tool, _fill(tool_input, home))


@pytest.mark.parametrize("tool,tool_input", ALLOWED)
def test_peer_keeps_normal_access(home, tool, tool_input):
    assert not run(home, tool, _fill(tool_input, home))


@pytest.mark.parametrize("agent", [None, "reviewer", "swe-workbench:reviewer", "other:peer-reviewer"])
def test_other_callers_are_untouched(home, agent):
    target = {"file_path": str(home / ".claude/projects/slug/memory/MEMORY.md")}
    assert not run(home, "Read", target, agent=agent)


def test_unprefixed_agent_type_is_guarded(home):
    target = {"file_path": str(home / ".claude/CLAUDE.md")}
    assert run(home, "Read", target, agent="peer-reviewer")


def test_hook_is_registered_for_every_guarded_tool():
    data = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    matchers = [entry["matcher"] for entry in data["hooks"]["PreToolUse"]
                if any("peer_isolation_guard.py" in hook["command"] for hook in entry["hooks"])]
    assert matchers == ["Read|Grep|Glob|Bash|Skill"]
