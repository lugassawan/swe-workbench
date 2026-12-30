"""Tests for the opt-in context-mode permission hook."""

import importlib.util
import json
import os
import shlex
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


ALLOWED = [
    "grep -E 'a{,255}' a.py",
    r"grep 'a\{1,3\}' a.py",
    r"grep 'a\{,3\}' a.py",
    "jq '.[] | select(.x == 1)' a.json",
    "jq '.[] > 1' a.json",
    "jq '.a == .b and .c' a.json",
    "jq '.[] | .x, .[] == 1' a.json",
    "grep -E 'a{,3}' a.py",
    "cd /tmp; /bin/ls -la",
    "cd src && ls",
    "echo hello world",
    "cat README.md",
    "cat -n a.py b.py",
    "/bin/cat README.md",
    "head -20 a.py",
    "head -n 20 a.py",
    "head -c 100 a.py",
    "tail -n +5 a.py",
    "tail -r a.py",
    "ls -la src",
    "wc -l a.py b.py",
    "grep -n foo a.py",
    "grep -iE 'a|b' a.py",
    "grep -e foo -e bar a.py",
    "grep -A 3 -B2 foo a.py",
    "grep foo a.py | head -5 | wc -l",
    "sed -n '1,20p' a.py",
    "sed -n 5p a.py",
    "jq -r '.name' package.json",
    "jq '.env.PATH' settings.json",
    "jq -c '.[] | select(.n == \"x\") | .id' data.json",
    "jq '.items | map(select(.size > 10 and .kind != null)) | length' data.json",
    "jq -r '.a[0].b[\"c d\"]?, .scripts | keys' package.json",
    "grep -E '(foo)+[0-9]{3}' a.py",
    "tail -n 100 a.py | grep -C 3 'x.*y'",
    "jq '.a, .b, .c' data.json",
    "sort -rn a.txt | uniq -c",
    "sort -k 2 -t , a.csv",
    "uniq a.txt",
    "cut -d : -f 1,3 a.txt",
    "find . -name '*.py' -type f",
    "find src tests -maxdepth 2 -not -name '*.pyc' -print",
    "git status --short",
    "git log --oneline -20",
    "git log -n 5 --format=%h main..HEAD",
    "git diff --stat HEAD~1",
    "git diff --cached -- src/a.py",
    "git show HEAD:src/a.py",
    "git --no-pager log --graph --all",
    "git grep -n 'def main' -- src",
    "git ls-files",
    "git blame -L 1,20 a.py",
    "git rev-parse --show-toplevel",
    "; ".join(["echo"] * 8),
    "echo '=== diff ==='; echo ---",
    "grep '=foo' README.md",
    "git log HEAD~5..HEAD",
    "git log -n5 --oneline",
    "git log -S needle -M -C90 --oneline",
    "git diff -U5",
    "git blame -M -C -L 1,20 a.py",
    "git diff main..feature -- src",
    "git show 'HEAD@{1}'",
    "git log -1 --format=%H%x20%s",
    "jq '.include' tsconfig.json",
    "jq '.range.def' a.json",
    "grep -E 'a{1,3}' a.py",
]

REFUSED = [
    r"grep -E 'a{\,32767}' a.py",
    r"grep 'a\{\,32767\}' a.py",
    r"grep -E 'a{1\,32767}' a.py",
    r"grep -E 'a{,3\0000}' a.py",
    r"grep -E '((a{\,255}){\,255}){\,255}' a.py",
    r"git grep -e 'a\{\,32767\}'",
    "git grep -E 'a{,32767}'",
    "grep -E 'a{,256}' a.py",
    # Linear, but refused: the check counts generators, not operands.
    "jq '.[][] == 1' a.json",
    "jq '.[] and .[]' a.json",
    "jq '.[] == .[]' a.json",
    "jq '.a[] < .b[]' a.json",
    "jq '.[] or .[]' a.json | jq -s length",
    "jq '.x | .[] != .[]' a.json",
    "grep -E 'a{,32767}' a.py",
    "grep 'a\\{,32767\\}' a.py",
    "git grep 'a\\{,32767\\}'",
    "grep -E -e 'x' -e 'a{,999}' a.py",
    # not on the list
    "rm a.py",
    "awk 1 a.py",
    "tee out",
    "xargs cat",
    "env",
    "/tmp/grep foo a.py",
    "./cat a.py",
    "; ".join(["echo"] * 9),
    # unknown or writing flags
    "cat --weird a.py",
    "ls --help",
    "tail -f a.log",
    "tail -F a.log",
    "wc --files0-from=list",
    "echo -n hello",
    "echo 'literal\\backslash'",
    # grep that reads files nobody named
    "grep -r foo .",
    "grep -R foo .",
    "grep -nr foo .",
    "grep -d recurse foo .",
    "grep -f patterns a.py",
    "grep --recursive foo .",
    # options after an operand parse differently on BSD and GNU
    "grep foo -e .env",
    "cat a.py -n",
    "sed -n 1p -i a.py",
    # sed
    "sed -i s/a/b/ a.py",
    "sed s/a/b/ a.py",
    "sed -n '1p;w out' a.py",
    "sed -n 's/a/b/w out' a.py",
    "sed -n -i 1p a.py",
    "sed -n 1p -e 1d a.py",
    "sed -n \u0661p a.py",
    # sort, uniq
    "sort -o out a.txt",
    "sort -oout a.txt",
    "sort --output=out a.txt",
    "sort -T /tmp a.txt",
    "sort --compress-program=sh a.txt",
    "uniq in.txt out.txt",
    # find
    "find . -delete",
    "find . -exec rm x ';'",
    "find . -execdir rm x ';'",
    "find . -ok rm x ';'",
    "find . -fprint out",
    "find . -fprintf out x",
    "find . -fls out",
    "find . -name",
    # jq
    "jq -n env",
    "jq -n 'env.HOME'",
    "jq -n '$ENV'",
    "jq -n '{a: env}'",
    "jq -n '\"\\(env)\"'",
    "jq -f prog.jq a.json",
    "jq -L lib . a.json",
    "jq 'import \"a\" as a; .' a.json",
    "jq 'include \"a\"; .' a.json",
    "jq --rawfile k .env -n '$k'",
    "jq --slurpfile k secrets.json -n '$k'",
    # git
    "git -c core.pager=sh log",
    "git -C /tmp log",
    "git --git-dir=x log",
    "git log --output=out",
    "git diff --output out",
    "git diff --ext-diff",
    "git show --textconv HEAD:a",
    "git diff --no-index a b",
    "git grep -O foo",
    "git grep -Ovim foo",
    "git grep --open-files-in-pager foo",
    "git grep --no-index foo",
    "git grep --untracked foo",
    "git blame --contents x a.py",
    "git push",
    "git commit -m x",
    "git checkout main",
    "git branch -D x",
    "git config user.name x",
    "git",
    "cd /tmp/other && git status",
    "git diff -- '*.env'",
    "git show ':(top).env'",
    # shell features
    "cat a.py > out",
    "cat < a.py",
    "cat a.py 2>/dev/null",
    "cat $(echo x)",
    "cat a.py &",
    "cat *.py",
    "cat =python",
    # devices and process memory
    "cat /dev/zero",
    "head -c 5 /dev/random",
    "cat /proc/self/environ",
    "cat /.vol/1/2",
    # git values it would not take from the next word
    "git diff -U .env",
    "git show -U .env",
    "git log -pU .env",
    "git log -U --output=out",
    "git diff -U --output=out",
    "git show -U --ext-diff",
    "git blame -CL .env",
    "git blame -ML .env",
    "git blame -CL --contents=.env a.py",
    "git blame -ML --contents=.env a.py",
    "git log -n --output=out",
    "git log -S --output=out",
    "git blame -L --contents=.env a.py",
    # git names files that the word does not spell
    "git show 'HEAD^{/a:b}:.env'",
    "git show 'HEAD@{2026-12-26 10:00}:.env'",
    "git diff HEAD:README..HEAD:.env",
    "git log -p -- '\\.env'",
    "git grep -n x -- '\\.env'",
    "git show HEAD -- '.e\\nv'",
    # diff outside the repository is an implicit --no-index
    "git diff ../empty ../other",
    "git diff ../empty .",
    "git diff /dev/null a.py",
    "git diff hosts.yml /home/u/.config",
    # runs gpg or ssh-keygen
    "git log -1 '--format=%G?'",
    "git log -1 '--pretty=%+GS'",
    # unbounded memory
    "jq -n '[range(1e12)]'",
    "jq -n 'repeat(1)'",
    "jq -n 'def f: f; f'",
    "grep -E '(((a{1,99}){1,99}){1,99}){1,99}' a.py",
    "git grep -E '(a{1,99}){1,99}'",
    "jq -n '$ ENV'",
    "cat a=~",
    # an empty quoted prefix still expands in zsh
    'echo ""~/x',
    "echo ''=ls",
    # lookups by inode, and BSD's old follow syntax
    "cat /.nofollow/.vol/1/2",
    "cat /.resolve/0/.vol/1/2",
    "tail +1f a.log",
    # git collapses ".." before deciding a path is outside the repository
    "git diff sub/../a.py b.py",
    # memory
    "git log -G '(((a{1,255}){1,255}){1,255})'",
    "git log '--grep=(a{1,9}){1,9}'",
    "find . -regex '(a{1,99}){1,99}'",
    "grep -E '(" + "a" * 300 + "){255}' a.py",
    "git log '--date=format:%1000000000d'",
    "jq -n '[0|recurse(.+1)]'",
    "jq -n '[limit(1000000000; 0)]'",
    "jq -n '[[0,1]|combinations(40)]'",
    "jq -n '$#ENV'",
    "git diff HEAD:certs/server.pem..abc1234",
    "git diff HEAD:id_rsa..abc1234",
    "jq -n '\"x\" * 999999999'",
    "jq -n '.[500000000] = 1'",
    "jq -n '.[5e8] = 1'",
    # jq: only the listed filters
    "jq -n '1.e9'",
    "jq -n --argjson n 500000000 '$n'",
    "jq -n '.[1] + .[2]'",
    "jq -n '[.,.]'",
    "jq -n '{a: .}'",
    "jq '..' a.json",
    "jq 'tojson' a.json",
    "jq 'map(., .)' a.json",
    "jq 'map(select(.[]))' a.json",
    "jq -n '.a |= 1'",
    "jq -n '\"\\(.)\"'",
    # regex shapes that are copied out, and huge widths
    "grep -E '((((a+)+)+)+)' a.py",
    "grep -E 'a++++++++' a.py",
    "grep -E '(ab){200}' a.py",
    "git log --grep='x\\(y\\)\\{9\\}'",
    "grep -E '(a*)b\\1' a.py",
    "git log '--format=%w(0,999999999,0)%s'",
    # numbers that make BSD tools allocate up front
    "echo a | cut -c 1-9000000000",
    "echo a | tail -n 99999999",
    "tail -999999999",
    "echo a | grep -C 99999999 a",
    "grep -999999999 a a.py",
    # many repetitions, and large bounds
    "grep '" + "a*" * 30 + "' a.py",
    "git grep -E '" + "a?" * 30 + "' a.py",
    "grep -E 'a{0,32767}' a.py",
    # commas multiply what a later stage collects
    "jq -n '1|.,.|.,.|.,.|.,.|.,.'",
    "jq -n '1|.,.,.,.' | jq '.,.,.' | jq -s length",
]

CREDENTIALS = [
    ".env",
    ".env.local",
    ".ENV",
    "config/.env.production",
    "/home/u/.ssh/id_rsa",
    "/home/u/.ssh/config",
    "/home/u/.aws/credentials",
    "/home/u/.gnupg/secring.gpg",
    "/home/u/.kube/config",
    "/home/u/.docker/config.json",
    "/home/u/.netrc",
    "/home/u/.npmrc",
    "/home/u/.pypirc",
    "/home/u/.config/gh/hosts.yml",
    "/home/u/.pgpass",
    "/home/u/.usqlpass",
    "/home/u/.config/usql/config.yaml",
    "/home/u/Library/Application Support/usql/config.yaml",
    "/home/u/.git-credentials",
    "certs/server.pem",
    "certs/server.key",
    "certs/bundle.p12",
    "deploy/prod.env",
    "/home/u/id_rsa",
    "/home/u/id_ed25519",
    "/home/u/.claude/.credentials.json",
    "/home/u/.config/gcloud/application_default_credentials.json",
    "/home/u/.config/git/credentials",
    "/home/u/.cargo/credentials.toml",
    "/home/u/.vault-token",
    "/home/u/.my.cnf",
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("code", ALLOWED)
def test_policy_allows(code, project):
    assert hook.is_read_only_shell(code, str(project))


@pytest.mark.parametrize("code", REFUSED)
def test_policy_refuses(code, project):
    assert not hook.is_read_only_shell(code, str(project))


@pytest.mark.parametrize("path", CREDENTIALS)
@pytest.mark.parametrize(
    "template",
    ["cat '{}'", "grep x '{}'", "head -1 '{}'", "jq . '{}'", "git show 'HEAD:{}'", "find '{}'"],
)
def test_policy_refuses_credential_operands(template, path, project):
    assert not hook.is_read_only_shell(template.format(path), str(project))


def test_grep_pattern_that_looks_like_a_secret_name_is_not_a_path(project):
    assert hook.is_read_only_shell("grep .env README.md", str(project))


def test_symlink_to_a_credential_is_refused_from_any_candidate_directory(project, tmp_path_factory):
    (project / ".env").write_text("K=v\n")
    (project / "notes").symlink_to(project / ".env")
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    assert not hook.is_read_only_shell("cat notes", str(project))
    # context-mode runs in the project root even when the session cwd moved.
    assert not hook.is_read_only_shell("cat notes", str(elsewhere))
    (elsewhere / "inner").symlink_to(project / ".env")
    assert not hook.is_read_only_shell(f"cd {elsewhere}; cat inner", str(project))


def test_git_diff_needs_a_repository(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    assert not hook.is_read_only_shell("git diff a b", str(tmp_path))


def test_git_diff_ignores_a_directory_that_only_looks_like_a_repository(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    assert not hook.is_read_only_shell("git diff a b", str(tmp_path))


def test_git_diff_does_not_borrow_another_candidate_repository(project, tmp_path_factory):
    other = tmp_path_factory.mktemp("other")
    (other / ".git").mkdir()
    (other / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    # context-mode may run in the project root, where this path is outside the repository.
    assert not hook.is_read_only_shell(f"git diff {other}/a {other}/b", str(other))


def test_cd_follows_the_shell_through_a_symlinked_parent(project):
    (project / ".env").write_text("K=v\n")
    (project / "a").mkdir()
    (project / "a" / "notes").symlink_to(project / ".env")
    (project / "deep" / "er").mkdir(parents=True)
    (project / "a" / "link").symlink_to(project / "deep" / "er")
    assert not hook.is_read_only_shell("cd a/link/..; cat notes", str(project))


def test_relative_operand_without_any_known_directory_is_refused(monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    assert not hook.is_read_only_shell("cat a.py", None)
    assert hook.is_read_only_shell("echo hi", None)


def test_import_annotations_are_postponed_for_python38():
    assert "from __future__ import annotations" in HOOK_PATH.read_text()


TOOL = "mcp__plugin_context-mode_context-mode__ctx_execute"
OPT_IN = "SWE_WORKBENCH_CONTEXT_MODE_READONLY"
ALLOW = '{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}\n'


def request():
    return {
        "hook_event_name": "PermissionRequest",
        "permission_mode": "plan",
        "cwd": str(HOOK_PATH.parent.parent),
        "tool_name": TOOL,
        "tool_input": {"language": "shell", "code": "echo safe"},
    }


# These tests cover the parser, so the hook is told it runs where there is no sandbox.
AS_LINUX = "import runpy, sys; sys.platform = 'linux'; runpy.run_path(sys.argv[1], run_name='__main__')"


def run_hook(payload, enabled="1", env_extra=None):
    env = dict(_CLEAN_ENV)
    env.pop(OPT_IN, None)
    if enabled is not None:
        env[OPT_IN] = enabled
    if env_extra:
        env.update(env_extra)
    result = subprocess.run(
        [sys.executable, "-c", AS_LINUX, str(HOOK_PATH)],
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


@pytest.mark.parametrize("mode", ["plan", "default", "acceptEdits", "auto", "dontAsk", None])
def test_every_permission_mode_is_eligible(mode):
    data = request()
    data["permission_mode"] = mode
    assert run_hook(encode(data)) == ALLOW


@pytest.mark.parametrize("tool", ["ctx_search", "ctx_stats"])
def test_read_only_context_mode_tools_are_allowed(tool):
    data = request()
    data["tool_name"] = f"mcp__plugin_context-mode_context-mode__{tool}"
    data["tool_input"] = {"queries": ["x"]} if tool == "ctx_search" else {}
    assert run_hook(encode(data)) == ALLOW
    assert run_hook(encode(data), enabled=None) == ""


@pytest.mark.parametrize("tool", ["ctx_doctor", "ctx_purge", "ctx_index", "ctx_batch", "ctx_upgrade"])
def test_other_context_mode_tools_are_never_allowed(tool):
    data = request()
    data["tool_name"] = f"mcp__plugin_context-mode_context-mode__{tool}"
    data["tool_input"] = {}
    assert run_hook(encode(data)) == ""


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
    assert run_hook(encode(data), env_extra={"PATH": str(tmp_path)}) == ALLOW
    assert not marker.exists()


def test_documented_example_matches_policy():
    root = HOOK_PATH.parent.parent
    docs = (root / "docs" / "hooks.md").read_text()
    tests_docs = (root / "tests" / "README.md").read_text()
    example = "git log --oneline -5 | head -c 400"
    assert f"### Approved example\n\n```sh\n{example}\n```" in docs
    assert hook.is_read_only_shell(example, str(root))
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
    monkeypatch.setattr(hook, "is_read_only_shell", lambda code, cwd: 1 / 0)
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        type("Input", (), {"buffer": __import__("io").BytesIO(encode(request()))})(),
    )
    assert hook.main() == 0
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


# The eight prompts that led to the sandbox route.
SCREENSHOTS = [
    {"code": """cd /repo; for f in agents/*.md; do echo "$(basename $f .md)|$(grep -m1 '^model:' $f)|$(grep -m1 '^effort:' $f)"; done"""},
    {"code": r"""cd /repo; /usr/bin/grep -rlE 'model-policy|model: (opus|sonnet)|xhigh' . --exclude-dir=node_modules --exclude-dir=.git | head -50; /usr/bin/git log --oneline -i --grep='model\|effort\|tier' -20"""},
    {"code": 'cat "$CTX_FILE"', "file": "agents/reviewer.md"},
    {"code": "cd /home/u/.claude/projects/x/memory; cut -c1-600 a.md; echo =====; cut -c1-600 b.md"},
    {"code": r"""cd /repo
echo "## axis mentions"; grep -rniE "five.axis|five axes|\baxes\b" tests agents --include='*.md' --include='*.py' --exclude-dir=node_modules | cut -c1-190 | head -45
echo "## principle skills"; ls skills | grep principle | tr '\n' ' '
echo; wc -c skills/principle-*/SKILL.md | sort -n | awk '{print $1,$2}'
echo "## review-contract"; ls shared/agents; wc shared/agents/review-contract.md"""},
    {"code": r"""cd /repo
grep -nE "reviewer|MODE=|auditor|axis" skills/workflow-pr-review/SKILL.md | cut -c1-420 | head -30
echo "## dev"; grep -rnE "swe-workbench:reviewer|swe-workbench:review\b|security-auditor|Phase 4" skills/workflow-development | cut -c1-330 | head -30"""},
    {"code": r"""cd /repo; wc -l docs/a.md pi/extensions/model-policy.ts; /usr/bin/grep -nE 'haiku|sonnet|effort' docs/a.md | cut -c1-260 | head -40; for f in agents/*.md; do echo "$(basename $f): $(/usr/bin/git log --format='%h %as %s' -G'^(model|effort):' -- $f | head -3 | tr '\n' ';')"; done"""},
    {"code": r"""cd /repo
sed -n 30,115p tests/test_principle_code_review_skill.py
echo "### peer tests"; sed -n 1,90p tests/test_peer_reviewer.py
echo "### length gates"; grep -rnE "300|LINE_BUDGET|max_lines|MAX_LINES" tests/validate.py bin/validate* scripts/validate* 2>/dev/null | head"""},
]

SANDBOXED_SHELL = [
    "cat a.py 2>&1",
    "grep x a.py &>/dev/null || echo none",
    "x=$(git rev-parse HEAD); echo \"$x\"",
    "if [ -f a.py ]; then wc -l < a.py; fi",
    "while read -r line; do echo \"$line\"; done < a.txt",
    "git -C /repo --no-pager status --short",
    "git branch --show-current; git worktree list; git stash list; git remote -v",
    "find . -name '*.py' -newer a.py",
    "echo 'rm -rf x; touch y > z'",
    "echo a # rm b > c",
    "echo $((1 > 0)) ${HOME}",
    "LC_ALL=C sort a.txt && D=docs; ls $D",
    "printf '%s\\n' a | sort; awk '{print $1}' a | head",
    "find . -name '*.py' -o -name \"*.md\"",
    "grep -i x a | sed -n 1p",
    "jq '.key' a.json",
    "grep -n process.env README.md; grep -n credentials README.md",
    "grep -n getline README.md; grep -rn 'system(' .",
    "cat .env",
    "cat a | for x do echo $x; done",
    "echo \"$(awk '{print $1}' a.txt)\"",
    "set -euo pipefail; ls",
    "set -- $line; echo $1",
    "grep -rn process.env . --exclude-dir=.git",
    "ls .git; jq .key f.json",
    "for x do echo $x; done",
    "awk -F'|' '{print $1}' a.txt",
    "awk '{print \"a|b\", $1}' a.txt",
    "git log --format='%h: %s' -3",
    "git log --only-matching $base..HEAD",
    "awk '{print $1}' a.txt | sort",
    "awk '$1 == 1 || $2 == 2 {print $1 || $2}' a.txt",
    "for f in a b; do echo $PATH $f; done",
    "cat a | while read -r line; do echo $line; done",
    "grep -n read PATH.md",
    "echo $(($n + 1)) ${#list[@]} ${f%.md} ${x:-$HOME}",
    "awk -F, -v n=1 '{print $n}' a.csv",
]

PROMPTED_SHELL = [
    "gh pr list",
    "go test ./...",
    "mkdir x",
    "cp a b",
    "npm test",
    "python3 -c 'print(1)'",
    "xargs rm",
    "echo hi > out.txt",
    "echo hi >> out.txt",
    "echo hi 2> err.txt",
    "echo hi >/dev/null.txt",
    "cat <<EOF\nx\nEOF",
    "cat <<< x",
    "diff <(ls a) <(ls b)",
    "echo `id`",
    "echo \"`id`\"",
    "echo $(mkdir x)",
    "echo \"a $(mkdir x) b\"",
    "echo \"unterminated",
    "ls; (mkdir x)",
    "PATH=/x mkdir y",
    "if mkdir x; then echo; fi",
    "$CMD --version",
    "\"$CMD\" --version",
    "./tool",
    "/opt/homebrew/bin/gh auth status",
    "git push",
    "git commit -m x",
    "git -c core.pager=x log",
    "git branch -D main",
    "git remote add o u",
    "git worktree add ../x",
    "git stash",
    "sed -i s/a/b/ a.py",
    "sed -ni 1p a.py",
    "sed --in-place s/a/b/ a.py",
    "find . -delete",
    "find . -exec rm {} ;",
    "find . -fprint out",
    "sort -o out a",
    "sort --output=out a",
    "rg --pre ./x pattern",
    "awk 'BEGIN{system(\"id\")}'",
    "awk 'BEGIN{\"id\" | getline x; print x}'",
    "awk 'BEGIN{print \"x\" | \"sh\"}'",
    "find . '-exec' id ;",
    "find . -ex''ec id ;",
    "find . -ex\\ec id ;",
    "git grep -Osh x",
    "git grep --open-files-in-pager=sh x",
    "git diff --ext-diff",
    "git log -p --textconv",
    "rg --hostname-bin ./x pattern",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor git status",
    "PATH=/x cat a",
    "GIT_EXTERNAL_DIFF=x; git diff",
    "cat(){ cat|cat& };cat",
    "f () { ls; }; f",
    "sleep 9 & echo",
    "ls & ls",
    'git show HEAD:.e""nv',
    "git show 'HEAD:.e'nv",
    "git show HEAD:.en\\v",
    "awk -f prog.awk a.txt",
    "git show HEAD:.env",
    "git show HEAD:deploy/prod.ENV",
    "git show HEAD:.en\\\nv",
    "x=nv; git show HEAD:.e$x",
    "git log -p -- .env",
    "x=for make do ls",
    "x=for sh do ls",
    "echo \"$(awk \"BEGIN{system(\\\"id\\\")}\")\"",
    "echo \"$(awk \"BEGIN{print 1 | \\\"sh\\\"}\")\"",
    "set -k; jq -n 1 X_Y=z",
    "set -o keyword; git status",
    "o=-k; set $o; git status",
    "jq -n 1 DYLD_INSERT_LIBRARIES=./m.dylib",
    "echo \"$(for PATH in ./t; do ls; done)\"",
    "echo \"$(echo x | { read PATH; ls; })\"",
    "read P{A,}TH; ls",
    "printf -v P[0] x; ls",
    "echo \"$(awk -v c=sh 'BEGIN{print 1 | c}')\"",
    "echo \"$(awk -v c=sh 'BEGIN{print \"a\" | c}')\"",
    "echo $(pwd)#; ./bin/helper",
    "echo $((1))#; mkdir x",
    "XDG_CONFIG_HOME=. git status",
    "HOME=. git status",
    "for HOME in .; do git status; done",
    "git grep --open-files=./p.sh N",
    "git log --ext-d",
    "git log --textc",
    "set -- 1; for x do id -u; done",
    "read -p ';' PATH; ls",
    "read < f PATH; ls",
    "read $x; ls",
    "x=PATH; printf -v $x y; ls",
    "printf -v \"$x\" y; ls",
    "# x\\\nfor PATH in ./tools; do ls; done",
    "# x\\\nread P\"AT\"H < dirs.txt; ls",
    "awk -v c=sh 'BEGIN{print (1||0) | c}'",
    "awk -v c=sh 'BEGIN{print /}/ | c}'",
    "awk 'BEGIN{sys''tem(1)}'",
    "awk \"BEGIN{sys\"\"tem(1)}\"",
    "awk \"BEGIN{print 1 | \\\"sh\\\"}\"",
    "o=-f; awk $o prog.awk",
    "awk -F, ${o} prog.awk",
    "p=HEAD:.e; git show ${p}nv",
    "git show HEAD:.{env,}",
    "echo a\\\\\ngit show HEAD:.env",
    "echo a\\\\\nawk 'BEGIN{system(1)}'",
    "awk -v c=sh 'BEGIN{print 1 | c}'",
    "awk 'BEGIN{c=1; printf \"x\" |& c}'",
    "awk -v c=sh 'BEGIN{print \"a;{}\" | c}'",
    "awk '{print | $1}' a",
    "for PATH in ./tools; do ls; done",
    "for \"PATH\" in ./tools; do ls; done",
    "echo ./tools | { read PATH; ls; }",
    "read -r PATH < dirs.txt; ls",
    "printf -v PATH %s ./tools; ls",
    "printf -vGIT_DIR x; git status",
    ": ${PATH:=./tools}; ls",
    "PATH+=:./tools; ls",
    "echo $((1) ) ; java X # ))",
    "echo ${x:-a # }\njava X",
    "echo \\ # ; mkdir x",
    "echo $'a\\'b'; mkdir x",
    "echo $((1) ); git show HEAD:.env # ))",
    "x=1; cat a | git show HEAD:.env",
    "awk -E prog.awk",
    "awk --fil=prog.awk",
    "echo ${x:-'}'}; java Hello.java # '",
    "echo $((java Hello.java) )\necho '))' # '",
    "# no-sandbox\ncat a.py",
]

SANDBOXED_PYTHON = [
    "import json\nprint(json.load(open('a.json')))",
    "import os, re, glob\nfor p in glob.glob('*.py'): print(os.path.getsize(p), re.compile('x'))",
    "import ast; ast.literal_eval('1'); 'a'.replace('a', 'w')",
    "open('a', 'rb').read().split(b',')",
    "print(open(os.path.join('a', 'b')).read().count('w'))",
    "print(item.key)",
    "print(data['pull_requests'])",
    "print(text.count('websocket'))",
    "from os import path",
    "open('.env').read()",
]

PROMPTED_PYTHON = [
    "open('a', 'w')",
    "open(os.path.join('a', 'b'), mode='a+')",
    "Path('a').open('x')",
    "open('a', 'r+b')",
    "Path('a').write_text('x')",
    "Path('a').unlink()",
    "os.remove('a')",
    "os.system('id')",
    "from os import system",
    "shutil.rmtree('a')",
    "import subprocess",
    "import os as o",
    "asyncio.create_subprocess_exec('id')",
    "import urllib.request",
    "import socket",
    "import ctypes",
    "import psutil",
    "loop.subprocess_exec(P, 'ls')",
    "loop.subprocess_shell('ls')",
    "import _cffi_backend",
    "import _frozen_importlib",
    "import runpy; runpy.run_path('helper.py')",
    "import sys; sys.path.insert(0, '.'); import helper",
    "from os import path, system",
    "import _socket",
    "import _posixsubprocess",
    "await asyncio.create_subprocess_exec('ls')",
    "for p in psutil.process_iter(['pid', 'environ']): print(p.info)",
    "from cffi import FFI",
    "import importlib",
    "__import__('os')",
    "eval('1')",
    "exec (code)",
    "# no-sandbox\nprint(1)",
]


@pytest.fixture
def sandbox(project, monkeypatch):
    monkeypatch.setattr(hook, "_sandbox_available", lambda: True)
    (project / "agents").mkdir()
    (project / "agents" / "reviewer.md").write_text("x\n")
    return project


def decide(cwd, **tool_input):
    data = request()
    data["cwd"] = str(cwd)
    data["tool_input"] = {"language": "shell", **tool_input}
    return hook.decide(data)


def rewritten_argv(decision):
    lines = decision["updatedInput"]["code"].split("\n", 1)
    assert lines[0].startswith("# ")
    return shlex.split(lines[1])


@pytest.mark.parametrize("params", SCREENSHOTS)
def test_screenshot_is_sandboxed(params, sandbox):
    decision = decide(sandbox, **params)
    assert decision is not None and decision["behavior"] == "allow"
    assert rewritten_argv(decision)[-2:] == ["shell", params["code"]]


@pytest.mark.parametrize("code", SANDBOXED_SHELL)
def test_shell_is_sandboxed(code, sandbox):
    assert decide(sandbox, code=code) is not None


@pytest.mark.parametrize("code", PROMPTED_SHELL)
def test_shell_still_prompts(code, sandbox):
    assert decide(sandbox, code=code) is None


@pytest.mark.parametrize("code", SANDBOXED_PYTHON)
def test_python_is_sandboxed(code, sandbox):
    assert rewritten_argv(decide(sandbox, language="python", code=code))[-2:] == ["python", code]


@pytest.mark.parametrize("code", PROMPTED_PYTHON)
def test_python_still_prompts(code, sandbox):
    assert decide(sandbox, language="python", code=code) is None


@pytest.mark.parametrize(
    "tool_input",
    [
        {"language": "javascript", "code": "1"},
        {"code": "ls", "background": True},
        {"code": "ls", "unknown": 1},
        {"code": ""},
        {"code": "echo a\0b"},
        {"code": "ls", "file": ".env"},
        {"code": "ls", "file": "/dev/zero"},
        {"code": "ls", "file": 3},
        {"code": "ls " + "a" * (64 * 1024)},
    ],
)
def test_sandbox_route_keeps_request_validation(tool_input, sandbox):
    assert decide(sandbox, **tool_input) is None


def test_rewrite_keeps_other_fields_and_round_trips_quotes_and_newlines(sandbox):
    code = """echo 'a "b"'\necho "it's $HOME" \\\n  done"""
    decision = decide(sandbox, code=code, file="agents/reviewer.md", intent="i", summary=True, timeoutMs=5)
    updated = decision["updatedInput"]
    assert {k: v for k, v in updated.items() if k != "code"} == {
        "language": "shell", "file": "agents/reviewer.md", "intent": "i", "summary": True, "timeoutMs": 5,
    }
    assert rewritten_argv(decision) == [
        sys.executable, "-I", str(HOOK_PATH.parent / "context_mode_sandbox.py"), "shell", code,
    ]
    assert updated["code"].startswith("""# echo 'a "b"'\n""")


@pytest.mark.parametrize("tool", ["ctx_search", "ctx_stats"])
def test_read_only_tools_are_not_rewritten(tool, sandbox):
    data = request()
    data["tool_name"] = f"mcp__plugin_context-mode_context-mode__{tool}"
    data["tool_input"] = {}
    assert hook.decide(data) == {"behavior": "allow"}


@pytest.mark.skipif(
    sys.platform != "darwin" or not os.access("/usr/bin/sandbox-exec", os.X_OK),
    reason="needs macOS sandbox-exec",
)
def test_hook_on_macos_prints_the_rewrite():
    env = {**_CLEAN_ENV, OPT_IN: "1"}
    result = subprocess.run(
        [sys.executable, str(HOOK_PATH)], input=encode(request()), capture_output=True, env=env, timeout=10
    )
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PermissionRequest"
    assert output["decision"]["updatedInput"]["code"].startswith("# echo safe\n")
