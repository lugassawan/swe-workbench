"""Tests for scripts/test-all.sh and the .githooks/pre-push gate.

The pre-push hook validates the plugin and shellchecks the shell files being pushed. It runs
no tests: CI (pr.yml) is the merge gate, and scripts/test-all.sh runs the suite on demand.
These tests pin the polite runner and the hook's behaviour, including that it stays test-free.
"""

from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV

ROOT = Path(__file__).parent.parent
TEST_ALL = ROOT / "scripts" / "test-all.sh"
PRE_PUSH = ROOT / ".githooks" / "pre-push"
ZERO = "0" * 40

PASSING_TEST = "def test_alpha():\n    assert True\n"
FAILING_TEST = "def test_alpha():\n    assert False, 'edited test must run'\n"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=repo, env=dict(_CLEAN_ENV), capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _write(repo: Path, rel: str, text: str = "") -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    """A small repo on `main`, with a feature branch checked out."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, "scripts/alpha.sh", "#!/bin/bash\necho alpha\n")
    _write(root, "scripts/gamma.sh", "#!/bin/bash\necho gamma\n")
    _write(root, "tests/test_alpha.py", PASSING_TEST)
    _write(root, "notes.txt", "unrelated\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "switch", "-q", "-c", "feature")
    return root


def _commit(repo: Path, *paths: str, text: str = "changed\n", delete: bool = False) -> str:
    for rel in paths:
        if delete:
            _git(repo, "rm", "-q", rel)
        elif rel.endswith(".sh") or rel.startswith(".githooks/"):
            _write(repo, rel, "#!/bin/bash\necho changed\n")
        else:
            _write(repo, rel, text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


# ── scripts/test-all.sh ───────────────────────────────────────────────────────

SHIM = textwrap.dedent(
    """\
    #!/bin/bash
    if [ "$1" = "-c" ]; then [ "${SHIM_XDIST:-0}" = "1" ]; exit $?; fi
    printf '%s\\n' "$@" > "$SHIM_OUT"
    exit "${SHIM_RC:-0}"
    """
)


@pytest.fixture
def runner(tmp_path):
    """Run test-all.sh with a shim `python3` that records its arguments."""
    shim_dir = tmp_path / "shim"
    shim_dir.mkdir()
    shim = shim_dir / "python3"
    shim.write_text(SHIM)
    shim.chmod(0o755)
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    out = tmp_path / "argv.txt"

    class Runner:
        lock = scratch / "swe-workbench-test-all.lock"

        def __call__(self, *args: str, xdist=True, rc=0, timeout=60, **extra: str):
            base = dict(_CLEAN_ENV)
            base.pop("SWE_WORKBENCH_TEST_WORKERS", None)
            env = {
                **base,
                "PATH": f"{shim_dir}:/usr/bin:/bin",
                "TMPDIR": str(scratch),
                "SHIM_OUT": str(out),
                "SHIM_XDIST": "1" if xdist else "0",
                "SHIM_RC": str(rc),
                **extra,
            }
            return subprocess.run(
                ["bash", str(TEST_ALL), *args],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout,
            )  # fmt: skip

        def argv(self) -> list[str]:
            return out.read_text().split() if out.exists() else []

    return Runner()


class TestTestAll:
    def test_defaults_to_three_workers_over_the_whole_suite(self, runner):
        done = runner()
        assert done.returncode == 0, done.stderr
        assert runner.argv() == ["-m", "pytest", "-n", "3", "--dist", "loadfile", "tests/"]

    def test_workers_flag_and_env_override(self, runner):
        assert runner("--workers", "2").returncode == 0
        assert runner.argv()[2:4] == ["-n", "2"]
        runner(SWE_WORKBENCH_TEST_WORKERS="5")
        assert runner.argv()[2:4] == ["-n", "5"]

    def test_one_worker_is_serial(self, runner):
        runner("--workers", "1")
        assert runner.argv() == ["-m", "pytest", "tests/"]

    def test_without_xdist_it_runs_serially_and_says_so(self, runner):
        done = runner(xdist=False)
        assert done.returncode == 0
        assert runner.argv() == ["-m", "pytest", "tests/"]
        assert "pytest-xdist" in done.stderr

    def test_paths_and_options_are_passed_through(self, runner):
        runner("tests/test_alpha.py", "-k", "beta")
        assert runner.argv()[-3:] == ["tests/test_alpha.py", "-k", "beta"]
        assert "tests/" not in runner.argv()[:-3]

    def test_exit_status_is_pytests(self, runner):
        assert runner(rc=5).returncode == 5

    def test_bad_worker_count_is_rejected(self, runner):
        assert runner("--workers", "many").returncode == 64

    def test_lock_is_released_after_a_run(self, runner):
        runner()
        assert not runner.lock.exists()

    def test_a_live_holder_blocks_until_the_timeout(self, runner):
        runner.lock.mkdir()
        (runner.lock / "pid").write_text(str(os.getpid()))
        done = runner(SWE_WORKBENCH_TEST_LOCK_TIMEOUT="2")
        assert done.returncode == 75
        assert "gave up waiting" in done.stderr
        assert runner.argv() == []
        assert runner.lock.exists(), "a live holder's lock must be left alone"

    def test_a_stale_lock_is_reclaimed(self, runner):
        child = subprocess.Popen(["true"])
        child.wait()
        runner.lock.mkdir()
        (runner.lock / "pid").write_text(str(child.pid))
        done = runner(SWE_WORKBENCH_TEST_LOCK_TIMEOUT="5")
        assert done.returncode == 0, done.stderr
        assert runner.argv() != []
        assert not runner.lock.exists()

    def test_no_lock_ignores_a_held_lock(self, runner):
        runner.lock.mkdir()
        (runner.lock / "pid").write_text(str(os.getpid()))
        done = runner("--no-lock", "tests/test_alpha.py")
        assert done.returncode == 0, done.stderr
        assert runner.lock.exists()


# ── .githooks/pre-push ────────────────────────────────────────────────────────

SHELLCHECK_SHIM = textwrap.dedent(
    """\
    #!/bin/bash
    printf '%s\\n' "$@" >> "$SHIM_SC_OUT"
    exit "${SHIM_RC:-0}"
    """
)


@pytest.fixture
def hook_repo(repo):
    """`repo` plus the real hook, a no-op validate.sh and a recording test-all.sh stub."""
    _write(repo, "scripts/validate.sh", "#!/bin/bash\nexit 0\n")
    _write(
        repo,
        "scripts/test-all.sh",
        '#!/bin/bash\nprintf "%s\\n" "$*" >> "$(dirname "$0")/../runner-args.txt"\n',
    )
    _write(repo, ".githooks/pre-push", PRE_PUSH.read_text(encoding="utf-8"))
    for rel in ("scripts/validate.sh", "scripts/test-all.sh", ".githooks/pre-push"):
        (repo / rel).chmod(0o755)
    # land the hook on `main`, so only what a test commits afterwards counts as "changed"
    _git(repo, "switch", "-q", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "hook")
    _git(repo, "switch", "-q", "feature")
    _git(repo, "merge", "-q", "--ff-only", "main")
    return repo


@pytest.fixture
def shellcheck(tmp_path):
    """A `shellcheck` shim first on PATH: records its arguments, exits with $SHIM_RC."""
    shim_dir = tmp_path / "sc-shim"
    shim_dir.mkdir()
    shim = shim_dir / "shellcheck"
    shim.write_text(SHELLCHECK_SHIM)
    shim.chmod(0o755)
    out = tmp_path / "shellcheck-args.txt"

    class Shellcheck:
        env = {
            "PATH": f"{shim_dir}:{_CLEAN_ENV.get('PATH', '/usr/bin:/bin')}",
            "SHIM_SC_OUT": str(out),
        }

        def checked(self, repo: Path) -> list[str]:
            """Repo-relative files passed to shellcheck, without its option arguments."""
            if not out.exists():
                return []
            root = repo.resolve()
            files = [a for a in out.read_text().split() if a.startswith("/")]
            return sorted(str(Path(a).resolve().relative_to(root)) for a in files)

        def called(self) -> bool:
            return out.exists()

        def options(self) -> list[str]:
            """The non-path arguments of every call (shellcheck's own flags)."""
            lines = out.read_text().split() if out.exists() else []
            return [a for a in lines if not a.startswith("/")]

    return Shellcheck()


def _push(repo: Path, *lines: str, **env: str):
    return subprocess.run(
        ["bash", str(repo / ".githooks" / "pre-push")],
        cwd=repo, env={**_CLEAN_ENV, **env}, input="\n".join(lines) + "\n",
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip


def _runner_calls(repo: Path) -> list[str]:
    """One entry per runner invocation, each the arguments it received."""
    path = repo / "runner-args.txt"
    return path.read_text().splitlines() if path.exists() else []


def _update(head: str, remote: str) -> str:
    return f"refs/heads/feature {head} refs/heads/feature {remote}"


class TestPrePushGate:
    def test_a_failing_validate_fails_the_push(self, hook_repo, shellcheck):
        _write(hook_repo, "scripts/validate.sh", "#!/bin/bash\nexit 1\n")
        head = _commit(hook_repo, "scripts/alpha.sh")
        done = _push(hook_repo, _update(head, ZERO), **shellcheck.env)
        assert done.returncode == 1
        assert not shellcheck.called()

    def test_a_failing_test_file_does_not_block_the_push(self, hook_repo, shellcheck):
        remote = _git(hook_repo, "rev-parse", "main")
        head = _commit(hook_repo, "tests/test_alpha.py", text=FAILING_TEST)
        done = _push(hook_repo, _update(head, remote), **shellcheck.env)
        assert done.returncode == 0, done.stdout + done.stderr
        assert _runner_calls(hook_repo) == []
        assert "edited test must run" not in done.stdout + done.stderr

    def test_only_the_changed_shell_files_reach_shellcheck(self, hook_repo, shellcheck):
        remote = _git(hook_repo, "rev-parse", "main")
        head = _commit(hook_repo, "scripts/alpha.sh", ".githooks/extra", "notes.txt")
        done = _push(hook_repo, _update(head, remote), **shellcheck.env)
        assert done.returncode == 0, done.stderr
        assert shellcheck.checked(hook_repo) == [".githooks/extra", "scripts/alpha.sh"]

    def test_a_failing_shellcheck_fails_the_push(self, hook_repo, shellcheck):
        head = _commit(hook_repo, "scripts/alpha.sh")
        done = _push(hook_repo, _update(head, ZERO), SHIM_RC="1", **shellcheck.env)
        assert done.returncode == 1

    def test_a_new_branch_is_compared_with_the_default_branch(self, hook_repo, shellcheck):
        _commit(hook_repo, "scripts/alpha.sh")
        head = _commit(hook_repo, "scripts/gamma.sh")
        done = _push(hook_repo, _update(head, ZERO), **shellcheck.env)
        assert done.returncode == 0, done.stderr
        assert shellcheck.checked(hook_repo) == ["scripts/alpha.sh", "scripts/gamma.sh"]

    def test_an_unknown_remote_sha_falls_back_to_the_default_branch(self, hook_repo, shellcheck):
        _commit(hook_repo, "scripts/alpha.sh")
        head = _commit(hook_repo, "scripts/gamma.sh")
        done = _push(hook_repo, _update(head, "1" * 40), **shellcheck.env)
        assert done.returncode == 0, done.stderr
        assert shellcheck.checked(hook_repo) == ["scripts/alpha.sh", "scripts/gamma.sh"]

    def test_ref_deletion_and_tags_are_skipped(self, hook_repo, shellcheck):
        head = _git(hook_repo, "rev-parse", "HEAD")
        done = _push(
            hook_repo,
            f"(delete) {ZERO} refs/heads/gone {head}",
            f"refs/tags/v1 {head} refs/tags/v1 {ZERO}",
            **shellcheck.env,
        )
        assert done.returncode == 0, done.stderr
        assert "no branch updates to check" in done.stdout
        assert not shellcheck.called()

    def test_without_a_default_branch_it_says_so_and_lets_the_push_through(
        self, hook_repo, shellcheck
    ):
        _git(hook_repo, "branch", "-m", "main", "trunk")
        head = _commit(hook_repo, "scripts/alpha.sh")
        done = _push(hook_repo, _update(head, ZERO), **shellcheck.env)
        assert done.returncode == 0, done.stderr
        assert "could not tell what changed" in done.stdout
        assert "shellcheck" in done.stdout
        assert not shellcheck.called()

    def test_shellcheck_runs_at_warning_severity(self, hook_repo, shellcheck):
        head = _commit(hook_repo, "scripts/alpha.sh")
        done = _push(hook_repo, _update(head, ZERO), **shellcheck.env)
        assert done.returncode == 0, done.stderr
        assert shellcheck.options() == ["-S", "warning"]

    def test_a_deleted_shell_file_is_not_handed_to_shellcheck(self, hook_repo, shellcheck):
        _commit(hook_repo, "scripts/gamma.sh", delete=True)
        head = _commit(hook_repo, "scripts/alpha.sh")
        done = _push(hook_repo, _update(head, ZERO), **shellcheck.env)
        assert done.returncode == 0, done.stderr
        assert shellcheck.checked(hook_repo) == ["scripts/alpha.sh"]

    def test_every_pushed_branch_is_checked(self, hook_repo, shellcheck):
        remote = _git(hook_repo, "rev-parse", "main")
        first = _commit(hook_repo, "scripts/alpha.sh")
        _git(hook_repo, "branch", "other", first)
        _git(hook_repo, "switch", "-q", "other")
        second = _commit(hook_repo, "scripts/gamma.sh")
        done = _push(
            hook_repo,
            f"refs/heads/feature {first} refs/heads/feature {remote}",
            f"refs/heads/other {second} refs/heads/other {first}",
            **shellcheck.env,
        )
        assert done.returncode == 0, done.stderr
        assert shellcheck.checked(hook_repo) == ["scripts/alpha.sh", "scripts/gamma.sh"]

    def test_one_unreadable_branch_does_not_hide_the_others(self, hook_repo, shellcheck):
        remote = _git(hook_repo, "rev-parse", "main")
        head = _commit(hook_repo, "scripts/alpha.sh")
        empty_tree = _git(hook_repo, "hash-object", "-t", "tree", "-w", "/dev/null")
        orphan = _git(hook_repo, "commit-tree", "-m", "unrelated", empty_tree)
        done = _push(
            hook_repo,
            f"refs/heads/feature {head} refs/heads/feature {remote}",
            f"refs/heads/orphan {orphan} refs/heads/orphan {ZERO}",
            **shellcheck.env,
        )
        assert done.returncode == 0, done.stderr
        assert "could not tell what changed for 1 ref(s)" in done.stdout
        assert shellcheck.checked(hook_repo) == ["scripts/alpha.sh"]

    def test_the_hook_runs_no_tests(self):
        code = [
            line
            for line in PRE_PUSH.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        ]
        body = "\n".join(code)
        for forbidden in ("pytest", "select-tests", "test-all.sh"):
            assert forbidden not in body
