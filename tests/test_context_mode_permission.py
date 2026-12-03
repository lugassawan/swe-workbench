"""Tests for the opt-in context-mode permission hook."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import _CLEAN_ENV

HOOK_PATH = Path(__file__).resolve().parents[1] / "hooks" / "context_mode_permission.py"
spec = importlib.util.spec_from_file_location("context_mode_permission", HOOK_PATH)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("/bin/ls", [["/bin/ls"]]),
        ("  echo '' \"a b\"; /bin/ls\n", [["echo", "", "a b"], ["/bin/ls"]]),
        (
            "cd /tmp && /bin/ls | /usr/bin/head -20 || echo none",
            [["cd", "/tmp"], ["/bin/ls"], ["/usr/bin/head", "-20"], ["echo", "none"]],
        ),
        (
            "'/usr/bin/grep' 'a|b(c); rm x > y &' file",
            [["/usr/bin/grep", "a|b(c); rm x > y &", "file"]],
        ),
        ("echo '$HOME \\ literal'", [["echo", "$HOME \\ literal"]]),
        ("/bin/ls;", [["/bin/ls"]]),
    ],
)
def test_lexer_accepts_literal_commands(code, expected):
    assert hook.parse_commands(code) == expected


@pytest.mark.parametrize(
    "code",
    [
        "",
        " ",
        "; /bin/ls",
        "/bin/ls;;echo hi",
        "/bin/ls &&",
        "/bin/ls | | echo hi",
        "/bin/ls ||| echo hi",
        "/bin/ls & echo hi",
        "/bin/ls |& echo hi",
        "echo $(id)",
        "echo `id`",
        'echo "$HOME"',
        "echo >file",
        "echo <file",
        "(echo hi)",
        "{ echo hi; }",
        "X=1 echo hi",
        "echo hi # comment",
        "/bin/ls *",
        "/bin/ls a?",
        "/bin/ls [ab]",
        "cd ~/src",
        "echo \\$HOME",
        'echo "\\$HOME"',
        "echo \\\nhi",
        "echo 'unterminated",
        'echo "unterminated',
        "echo hi\r",
        "echo hi\x7f",
        "echo hi\x00",
        "echo hi\n\n/bin/ls",
        "if echo hi; then echo ok; fi",
        "echo 'a\nb'",
        "echo 'a\tb'",
        'echo "a\nb"',
        'echo "a\tb"',
    ],
)
def test_lexer_rejects_uncertain_syntax(code):
    with pytest.raises(hook.UnsafeShell):
        hook.parse_commands(code)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("/usr/bin/grep -rn foo src | /usr/bin/head -20", False),
        ("/usr/bin/sed -n '5p' notes.txt", False),
        ("cd /tmp; /bin/ls -la", False),
        ("grep -rn foo src", False),
        ("/tmp/grep foo src", False),
        ("/usr/bin/sed -n '1p;w out' file", False),
        ("/usr/bin/sed -n 1p *", False),
        ("/bin/ls && rm file", False),
        ("/usr/bin/grep foo file > out", False),
        ("/usr/bin/grep --filter=command foo file", False),
        ("echo $(id)", False),
        ("/usr/bin/grep -Eiv 'a|b' ./-file", False),
        ("/usr/bin/grep -- foo file", False),
        ("/usr/bin/grep foo -file", False),
        ("/usr/bin/grep -e foo file", False),
        ("/usr/bin/grep -f file foo", False),
        ("/usr/bin/grep", False),
        ("/usr/bin/sed -n 1,20p file", False),
        ("/usr/bin/sed -n ١p file", False),
        ("/usr/bin/sed -n 1p -i file", False),
        ("/usr/bin/head -n 5 file", False),
        ("/usr/bin/tail -c20 file", False),
        ("/usr/bin/tail -f file", False),
        ("/usr/bin/head -n +5 file", False),
        ("/usr/bin/head -n file", False),
        ("/usr/bin/cut -c 1-3,5- file", False),
        ("/usr/bin/cut -f1,2 -d ':' -s file", False),
        ("/usr/bin/cut -c 0 file", False),
        ("/usr/bin/cut -c 1 -d : file", False),
        ("/usr/bin/cut -f1 -d ab file", False),
        ("/usr/bin/wc -clw file", False),
        ("/usr/bin/wc --files0-from=x", False),
        ("/bin/ls -aAlhdF ./-file", False),
        ("/usr/bin/ls --help", False),
        ("cd relative", False),
        ("cd /tmp /var", False),
        ("echo hello world", True),
        ("echo -n hello", False),
        ("echo 'literal\\backslash'", False),
        ("/usr/bin/grep '$HOME' file", False),
        ("/usr/bin/grep 'a\\b' file", False),
        ("/bin/ls; /bin/ls > file", False),
        ("/bin/ls && /usr/bin/tail -f file", False),
        ("/usr/bin/tail +1f file", False),
        ("/usr/bin/head /dev/zero", False),
        ("/usr/bin/head -c 65537 /dev/zero", False),
        ("/usr/bin/head -c 65536 /dev/zero", True),
        ("/usr/bin/head -c1 file", True),
        ("/usr/bin/head -c0 file", False),
        ("/usr/bin/head -c01 file", False),
        ("/usr/bin/head -c+1 file", False),
        ("/usr/bin/head -c١ file", False),
        ("/usr/bin/head -c 2 -", False),
        ("/usr/bin/head -c 2 +file", False),
        ("/usr/bin/head -c 2 ./+file", True),
        ("/usr/bin/head -c 2 file other", False),
        ("/usr/bin/head -c 2", False),
        ("/usr/bin/head -c 32768 a; /usr/bin/head -c 32768 b", True),
        ("/usr/bin/head -c 65536 a || echo x", False),
        ("; ".join(["echo"] * 8), True),
        ("; ".join(["echo"] * 9), False),
        ("echo " + " ".join(["x"] * 65), False),
        ("/usr/bin/head -c 1 " + "a" * 1025, False),
        ("cd /" + "a" * 1024, False),
    ],
)
def test_policy(code, expected):
    assert hook.is_read_only_shell(code) is expected


def test_stdout_budget_counts_utf8_bytes_and_all_branches():
    assert hook.is_read_only_shell("/usr/bin/head -c 65530 file; echo é")
    assert not hook.is_read_only_shell("/usr/bin/head -c 65534 file || echo é")
    assert not hook.is_read_only_shell("/usr/bin/head -c 65536 file | echo")


def test_system_head_obeys_byte_limit_with_binary_and_symlink(tmp_path):
    data = tmp_path / "data"
    data.write_bytes((b"\xff" * 70000) + b"\n")
    link = tmp_path / "link"
    link.symlink_to(data)
    for option in (["-c", "65536"], ["-c65536"]):
        result = subprocess.run(
            ["/usr/bin/head", *option, str(link)],
            capture_output=True,
            timeout=5,
            check=True,
            env=dict(_CLEAN_ENV),
        )
        assert len(result.stdout) == 65536
        assert result.stdout == b"\xff" * 65536


def test_import_annotations_are_postponed_for_python38():
    assert "from __future__ import annotations" in HOOK_PATH.read_text()


TOOL = "mcp__plugin_context-mode_context-mode__ctx_execute"
OPT_IN = "SWE_WORKBENCH_CONTEXT_MODE_READONLY"
ALLOW = '{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}\n'


def request():
    return {
        "hook_event_name": "PermissionRequest",
        "permission_mode": "plan",
        "tool_name": TOOL,
        "tool_input": {"language": "shell", "code": "echo safe"},
    }


def run_hook(payload, enabled="1", env_extra=None):
    env = dict(_CLEAN_ENV)
    env.pop(OPT_IN, None)
    if enabled is not None:
        env[OPT_IN] = enabled
    if env_extra:
        env.update(env_extra)
    result = subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=payload,
        capture_output=True,
        env=env,
        timeout=10,
    )
    assert result.returncode == 0
    assert result.stderr == b""
    return result.stdout.decode()


def encode(value):
    return json.dumps(value).encode()


@pytest.mark.parametrize(
    "enabled, expected", [("1", ALLOW), (None, ""), ("", ""), ("0", ""), ("true", "")]
)
def test_opt_in_hook(enabled, expected):
    assert run_hook(encode(request()), enabled) == expected


@pytest.mark.parametrize(
    "updates",
    [
        {"hook_event_name": "PreToolUse"},
        {"permission_mode": "default"},
        {"tool_name": "Bash"},
        {"tool_input": []},
        {"tool_input": None},
        {"tool_input": {"language": "python", "code": "/bin/ls"}},
        {"tool_input": {"language": "shell", "code": ["/bin/ls"]}},
        {"tool_input": {"language": "shell", "code": "echo $(id)"}},
        {"tool_input": {"language": "shell", "code": ""}},
    ],
)
def test_request_invalid_envelope(updates):
    data = request()
    data.update(updates)
    assert run_hook(encode(data)) == ""


@pytest.mark.parametrize(
    "key,value,allowed",
    [
        ("background", False, True),
        ("background", True, False),
        ("background", 0, False),
        ("background", "false", False),
        ("intent", "search", True),
        ("intent", None, False),
        ("summary", True, True),
        ("summary", 1, False),
        ("timeoutMs", 1, True),
        ("timeoutMs", 600000, True),
        ("timeoutMs", True, False),
        ("timeoutMs", 0, False),
        ("timeoutMs", 600001, False),
        ("timeoutMs", 1.5, False),
        ("file", "/tmp/x", False),
        ("unknown", "x", False),
    ],
)
def test_request_optional_fields(key, value, allowed):
    data = request()
    data["tool_input"][key] = value
    assert run_hook(encode(data)) == (ALLOW if allowed else "")


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not json",
        b"\xff",
        b"[]",
        b"null",
        b'{"a":NaN}',
        b'{"permission_mode":"plan","permission_mode":"default"}',
        b'{"tool_input":{"code":"x","code":"y"}}',
        b"[" * 2000 + b"]" * 2000,
        b" " * (256 * 1024 + 1),
    ],
)
def test_hook_malformed_request(payload):
    assert run_hook(payload) == ""


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (
            b'"permission_mode": "plan"',
            b'"permission_mode": "default", "permission_mode": "plan"',
        ),
        (b'"code": "echo safe"', b'"code": "rm file", "code": "echo safe"'),
        (b'"hook_event_name":', b'"extra": NaN, "hook_event_name":'),
    ],
)
def test_hook_rejects_ambiguous_otherwise_valid_json(old, new):
    payload = encode(request()).replace(old, new, 1)
    assert payload != encode(request())
    assert hook.approves(json.loads(payload))
    assert run_hook(payload) == ""


@pytest.mark.parametrize(
    ("code", "allowed"),
    [
        ("/usr/bin/head -c 65536 /dev/zero", True),
        ("/usr/bin/head /dev/zero", False),
        ("/usr/bin/tail +1f file", False),
        ("echo 'a\nb'", False),
        ("echo 'a\tb'", False),
        ("/usr/bin/head -c 65536 file; echo x", False),
    ],
)
def test_hook_enforces_output_budget(code, allowed):
    data = request()
    data["tool_input"]["code"] = code
    assert run_hook(encode(data)) == (ALLOW if allowed else "")


def test_request_code_size_boundaries():
    data = request()
    data["tool_input"]["code"] = "echo " + "a" * (64 * 1024 - 5)
    assert run_hook(encode(data)) == ALLOW
    data["tool_input"]["code"] += "a"
    assert run_hook(encode(data)) == ""


def test_hook_does_not_probe_path(tmp_path):
    fake = tmp_path / "head"
    marker = tmp_path / "ran"
    fake.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    fake.chmod(0o755)
    data = request()
    data["tool_input"]["code"] = "head -c 1 file"
    assert run_hook(encode(data), env_extra={"PATH": str(tmp_path)}) == ""
    data["tool_input"]["code"] = "/usr/bin/head -c 1 file"
    assert run_hook(encode(data), env_extra={"PATH": str(tmp_path)}) == ALLOW
    assert not marker.exists()


def test_documented_example_matches_policy():
    root = HOOK_PATH.parent.parent
    docs = (root / "docs" / "hooks.md").read_text()
    tests_docs = (root / "tests" / "README.md").read_text()
    example = "/usr/bin/head -c 32 notes.txt"
    assert f"### Approved example\n\n```sh\n{example}\n```" in docs
    assert hook.is_read_only_shell(example)
    assert OPT_IN in docs
    assert (
        "python3 -m pytest tests/test_context_mode_permission.py tests/test_hooks_json_wiring.py tests/test_validate.py -q"
        in tests_docs
    )


def test_hook_unsupported_platform_and_exception(monkeypatch, capsys):
    monkeypatch.setenv(OPT_IN, "1")
    monkeypatch.setattr(hook.sys, "platform", "win32")
    assert hook.main() == 0
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(hook.sys, "platform", "linux")
    monkeypatch.setattr(hook, "is_read_only_shell", lambda code: 1 / 0)
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        type("Input", (), {"buffer": __import__("io").BytesIO(encode(request()))})(),
    )
    assert hook.main() == 0
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""
