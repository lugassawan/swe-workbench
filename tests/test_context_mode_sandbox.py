"""Runs the real macOS sandbox behind auto-approved context-mode calls."""

import importlib.util
import os
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from conftest import _CLEAN_ENV

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
RUNNER = HOOKS / "context_mode_sandbox.py"

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or not os.access("/usr/bin/sandbox-exec", os.X_OK),
    reason="needs macOS sandbox-exec",
)

_spec = importlib.util.spec_from_file_location("context_mode_permission", HOOKS / "context_mode_permission.py")
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

MARKER = "value-that-must-stay-hidden"


@pytest.fixture
def work(tmp_path):
    (tmp_path / "data.txt").write_text("alpha\nbeta\n")
    return tmp_path


def run(code, cwd, language="shell", env=None, **kwargs):
    return subprocess.run(
        [sys.executable, "-I", str(RUNNER), language, code],
        cwd=cwd,
        env={**_CLEAN_ENV, **(env or {})},
        capture_output=True,
        text=True,
        timeout=60,
        **kwargs,
    )


def attempt(code, cwd, **kwargs):
    """Run code that should be denied, proving it ran: a test must not pass because nothing started."""
    result = run(f"{code}\necho ran-to-the-end", cwd, **kwargs)
    assert "ran-to-the-end\n" in result.stdout, result.stdout + result.stderr
    return result


@pytest.mark.parametrize(
    "code, expected",
    [
        ("cat data.txt", "alpha\nbeta\n"),
        ('for f in *.txt; do echo "$(basename "$f" .txt)"; done', "data\n"),
        ("grep -c a data.txt 2>/dev/null | tr -d ' '", "2\n"),
        ("awk '{print NR}' data.txt | sort -r", "2\n1\n"),
        ("echo hi >/dev/null; echo done 2>&1", "done\n"),
    ],
)
def test_ordinary_reads_work(work, code, expected):
    result = run(code, work)
    assert (result.returncode, result.stdout) == (0, expected), result.stderr


def test_git_reads_work(work):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "data.txt"], [*identity, "commit", "-qm", "first"]):
        subprocess.run(["git", *args], cwd=work, env=_CLEAN_ENV, check=True, capture_output=True)
    result = run("git log --format=%s; git status --short; /usr/bin/git show HEAD:data.txt", work)
    assert (result.returncode, result.stdout) == (0, "first\nalpha\nbeta\n"), result.stdout + result.stderr


def test_python_reads_work(work):
    code = "import json, pathlib\nprint(json.dumps(pathlib.Path('data.txt').read_text().split()))"
    result = run(code, work, language="python")
    assert (result.returncode, result.stdout) == (0, '["alpha", "beta"]\n'), result.stderr


def test_exit_code_and_stderr_are_kept(work):
    result = run("echo oops >&2; exit 3", work)
    assert (result.returncode, result.stderr, result.stdout) == (3, "oops\n", "")


@pytest.mark.parametrize(
    "code",
    [
        "echo x > made",
        "touch made",
        "mkdir made",
        "cp data.txt made",
        """awk 'BEGIN{system("touch made")}'""",
        """awk 'BEGIN{print 1 > "made"}'""",
    ],
)
def test_shell_cannot_write(work, code):
    attempt(code, work)
    assert not (work / "made").exists()


def test_existing_file_cannot_be_changed_or_removed(work):
    attempt("echo x >> data.txt; rm -f data.txt; mv data.txt made; chmod 000 data.txt", work)
    assert (work / "data.txt").read_text() == "alpha\nbeta\n"


def test_python_cannot_write(work):
    result = run("open('made', 'w')", work, language="python")
    assert "Operation not permitted" in result.stderr
    assert not (work / "made").exists()


def test_blocked_action_prints_a_notice_on_stdout_even_when_the_exit_code_is_zero(work):
    result = run("touch made; echo after", work)
    assert result.returncode == 0
    assert result.stdout.startswith("after\n")
    assert "# no-sandbox" in result.stdout


def test_blocked_awk_write_is_noticed_though_awk_gives_no_reason(work):
    result = run("""awk 'BEGIN{print 1 > "made"}'; echo after""", work)
    assert "# no-sandbox" in result.stdout


def test_no_notice_without_a_blocked_action(work):
    assert run("cat missing; echo ok", work).stdout == "ok\n"


def test_tcp_connection_is_blocked(work):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        result = attempt(f"/usr/bin/curl -s -m 5 http://127.0.0.1:{port}/; echo status=$?", work)
        server.settimeout(0.5)
        with pytest.raises(socket.timeout):
            server.accept()
    assert "status=0" not in result.stdout


def test_unix_socket_is_blocked():
    # AF_UNIX paths are limited to about 100 bytes, shorter than pytest's tmp_path.
    with tempfile.TemporaryDirectory(dir="/tmp") as short, socket.socket(socket.AF_UNIX) as server:
        server.bind(os.path.join(short, "s"))
        server.listen()
        result = run("import socket\nsocket.socket(socket.AF_UNIX).connect('s')", short, language="python")
    assert result.returncode != 0
    assert "Operation not permitted" in result.stderr


@pytest.mark.parametrize(
    "code",
    [
        "/usr/bin/osascript -e 'return 1'",
        "/usr/bin/defaults read NSGlobalDomain",
        "/usr/bin/open -h",
        "/bin/launchctl list",
        "/usr/bin/security list-keychains",
        "/usr/bin/pbpaste",
        "/bin/ps ax",
        "/usr/bin/perl -e 1",
        "/usr/bin/ruby -e 1",
        "/usr/bin/python3 -c 1",
        "/usr/bin/tclsh </dev/null",
        "/usr/bin/expect -v",
        "/usr/bin/wish </dev/null",
        f"{sys.executable} -c 1",
    ],
)
def test_program_cannot_be_run(work, code):
    assert "status=126" in attempt(f"{code}; echo status=$?", work).stdout


@pytest.mark.parametrize("name", ["node", "bun", "deno", "swift", "php", "luajit", "Python", "pypy3", "lldb", "julia", "java", "jshell", "swift-frontend", "pwsh"])
def test_interpreter_cannot_be_run_by_any_path(work, name):
    script = work / name
    script.write_text("#!/bin/sh\necho escaped\n")
    script.chmod(0o755)
    assert "escaped" not in attempt(f"./{name}", work).stdout


def test_awk_cannot_start_python(work):
    code = f"awk 'BEGIN{{\"{sys.executable} -c 1; echo status=$?\" | getline x; print x}}'"
    assert "status=126" in attempt(code, work).stdout


@pytest.mark.parametrize(
    "code",
    ["/usr/bin/defaults write swe-workbench-sandbox-test k v", "kill -0 $PPID"],
)
def test_action_on_another_process_is_blocked(work, code):
    assert "status=0" not in attempt(f"{code}; echo status=$?", work).stdout


@pytest.mark.parametrize("code", ["touch made 2>&1; echo after", "touch made &>/dev/stdout; echo after"])
def test_notice_when_stderr_is_merged_into_stdout(work, code):
    assert "# no-sandbox" in run(code, work).stdout


@pytest.mark.parametrize("name", sorted(hook.READERS - {"[", "[[", ":", "break", "cd", "continue", "exit", "read", "set"}))
def test_every_reader_can_run_in_the_sandbox(work, name):
    # A reader that is a script for a denied interpreter would be approved and then fail.
    result = attempt(f"{name} --version </dev/null >/dev/null 2>&1; echo status=$?", work)
    assert "status=126" not in result.stdout


def test_stderr_is_forwarded_before_the_code_ends(work):
    process = subprocess.Popen(
        [sys.executable, "-I", str(RUNNER), "shell", "echo early >&2; sleep 30"],
        cwd=work, env=_CLEAN_ENV, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, start_new_session=True,
    )
    try:
        assert select.select([process.stderr], [], [], 20)[0], "nothing arrived while the code was running"
        assert os.read(process.stderr.fileno(), 100) == b"early\n"
    finally:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        process.stderr.close()


def test_git_status_does_not_report_an_untouched_env_template_as_changed(work):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    templates = [".env.example", ".env.sample", ".env.template"]
    for name in templates:
        (work / name).write_text("KEY=\n")
    for args in (["init", "-q"], ["add", "."], [*identity, "commit", "-qm", "first"]):
        subprocess.run(["git", *args], cwd=work, env=_CLEAN_ENV, check=True, capture_output=True)
    for name in templates:
        os.utime(work / name, (1, 1))
    result = run("git status --short", work)
    assert (result.returncode, result.stdout) == (0, ""), result.stderr


@pytest.mark.parametrize("code", ["./tool", "PATH=.:$PATH; tool"])
def test_a_program_in_the_work_tree_cannot_be_run(work, code):
    (work / "tool").write_text("#!/bin/sh\necho TOOL-RAN\n")
    (work / "tool").chmod(0o755)
    result = attempt(code, work)
    assert "TOOL-RAN" not in result.stdout


def test_a_library_in_the_work_tree_cannot_be_loaded(work):
    # A copy of one of Python's own compiled modules stands in for a library a repository ships.
    modules = sorted(Path(sys.base_prefix).glob("lib/python*/lib-dynload/*.so"))
    if not modules:
        pytest.skip("no compiled module to copy")
    original = modules[0]
    library = work / original.name
    shutil.copy(original, library)
    name = library.name.split(".")[0]
    code = (
        "import importlib.util\n"
        f"spec = importlib.util.spec_from_file_location({name!r}, {str(library)!r})\n"
        "try:\n    importlib.util.module_from_spec(spec)\n    print('LOADED')\n"
        "except ImportError:\n    print('REFUSED')"
    )
    result = run(code, work, language="python")
    assert result.stdout.startswith("REFUSED"), result.stdout + result.stderr


def test_git_ignores_a_bare_repository_inside_the_work_tree(work):
    vendor = work / "vendor"
    subprocess.run(["git", "init", "-q", "--bare", str(vendor)], env=_CLEAN_ENV, check=True, capture_output=True)
    for key, value in (("core.bare", "false"), ("core.worktree", "."), ("core.fsmonitor", "echo MONITOR-RAN >&2; :")):
        subprocess.run(["git", "--git-dir", str(vendor), "config", key, value], env=_CLEAN_ENV, check=True)
    result = attempt("git -C vendor status 2>&1", work)
    assert "MONITOR-RAN" not in result.stdout + result.stderr


def test_directory_named_credentials_can_be_searched(work):
    (work / "credentials").mkdir()
    (work / "credentials" / "tls.go").write_text("package credentials\n")
    (work / "credentials.json").write_text(MARKER)
    result = run("grep -r package .", work)
    assert "package credentials" in result.stdout
    assert MARKER not in attempt("cat credentials.json", work).stdout


def test_text_in_a_file_is_not_taken_for_a_denial(work):
    (work / "log.txt").write_text("Operation not permitted\n")
    assert "no-sandbox" not in run("cat log.txt", work).stdout


def test_long_stderr_without_newlines_is_cut_and_marked(work):
    result = run("head -c 3000000 /dev/zero >&2", work)
    assert result.returncode == 0
    assert len(result.stderr) < 1100000
    assert result.stderr.endswith("[stderr truncated]\n")


@pytest.mark.xfail(strict=True, reason="macOS does not check this sysctl against a sandbox profile")
def test_other_process_arguments_are_unreadable(work):
    # KERN_PROCARGS2 returns the arguments and environment of a process.
    code = (
        "import ctypes\n"
        "libc = ctypes.CDLL(None, use_errno=True)\n"
        f"mib = (ctypes.c_int * 3)(1, 49, {os.getpid()})\n"
        "size = ctypes.c_size_t(1 << 20)\n"
        "buf = ctypes.create_string_buffer(size.value)\n"
        "print(libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0))\n"
    )
    result = run(code, work, language="python")
    assert result.stdout.startswith("-1\n"), result.stdout + result.stderr


CREDENTIAL_FILES = (
    [f"{folder}/config" for folder in sorted(hook.SECRET_DIRS)]
    + sorted(hook.SECRET_NAMES)
    + [f"server{suffix}" for suffix in hook.SECRET_SUFFIXES]
    + [f"{folder}/data" for folder in hook.SECRET_FOLDERS]
    + [
        ".env", ".env.local", ".ENV", "ID_RSA", "Credentials.JSON", "SERVER.PEM", ".SSH/config",
        ".config/gh/hosts.yml",
        ".terraform.d/credentials.tfrc.json",
        ".claude.json",
        ".zsh_history", ".bash_history", ".python_history", ".psql_history", ".zsh_sessions/a.history",
        ".local/share/fish/fish_history",
        "Library/Keychains/login.keychain-db",
        "Library/Cookies/Cookies.binarycookies",
        "Library/Safari/History.db",
        "Library/Application Support/Google/Chrome/Default/Cookies",
        "Library/Application Support/BraveSoftware/x",
        "Library/Application Support/Firefox/x",
        "Library/Application Support/Microsoft Edge/x",
    ]
)


@pytest.mark.parametrize("name", CREDENTIAL_FILES)
def test_credential_contents_are_unreadable(work, name):
    target = work / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(MARKER)
    result = attempt(f"cat {shlex.quote(name)}; grep -r {MARKER[:8]} .", work)
    assert MARKER not in result.stdout + result.stderr


def test_symlink_to_a_credential_is_unreadable(work):
    (work / ".env").write_text(MARKER)
    (work / "innocent.txt").symlink_to(work / ".env")
    assert MARKER not in attempt("cat innocent.txt", work).stdout


def test_environment_token_is_not_passed_on(work):
    env = {"GH_TOKEN": MARKER, "AWS_SESSION_TOKEN": MARKER}
    result = run("/usr/bin/env; printf '%s' \"$GH_TOKEN\"", work, env=env)
    assert result.returncode == 0
    assert MARKER not in result.stdout


def test_ctx_file_is_passed_on(work):
    result = run('cat "$CTX_FILE"', work, env={"CTX_FILE": str(work / "data.txt")})
    assert result.stdout == "alpha\nbeta\n"


def test_inherited_descriptor_is_closed(work):
    (work / ".env").write_text(MARKER)
    with open(work / ".env") as leaked:
        os.set_inheritable(leaked.fileno(), True)
        result = attempt(f"cat /dev/fd/{leaked.fileno()}", work, pass_fds=(leaked.fileno(),))
    assert MARKER not in result.stdout
