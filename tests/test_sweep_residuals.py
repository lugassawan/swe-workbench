"""Tests for bin/swe-workbench-sweep-residuals.

PR-scoped backstop invoked by workflow-cleanup-merged's Residual Sweep step, after
cleanup-merged has already independently verified via `gh pr view` that the PR is
MERGED. Force-removes rimba worktrees (pr-review-<N>, pr-followup-<N>,
address-feedback-<N>, review-<mode>-<N> per postable specialist mode) and their
/tmp/swe-workbench-* state-file JSON, all scoped to one specific PR number.

Mirrors tests/test_delete_branches.py's harness conventions: real git repos built
with subprocess.run(..., env=_CLEAN_ENV), no mocking of git itself. Artifact tests
call the script's internal seam with a tmp_path-bound root, so they never read or
remove state from the live /tmp hierarchy.

The `KEY=VALUE` stdout contract was later replaced with the standard JSON envelope
(schema `swb.sweep-residuals/1`, see shared/docs/runtime-result-contract.md) —
`retained_worktrees`/`failed_removals` are now `[{path, reason}]` arrays rather than
bare counts. `_assert_contract`'s `retained_wt`/`failed` parameters still take an
expected *count* (checked against array length) so nearly every existing call site
is unchanged; a handful of dedicated tests assert the actual path/reason content.
"""

import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import _CLEAN_ENV

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "bin"))

from swe_workbench_runtime import handoff_state

SCRIPT = ROOT / "bin" / "swe-workbench-sweep-residuals"
NEW_RUN_DIR = ROOT / "bin" / "swe-workbench-new-run-dir"
REAP_RUN_DIR = ROOT / "bin" / "swe-workbench-reap-run-dir"
REVIEW_MD = Path(__file__).parent.parent / "commands" / "review.md"

TMP = Path("/tmp")
PR_REVIEW_DIR = TMP / "swe-workbench-pr-review"
ADDR_FEEDBACK_DIR = TMP / "swe-workbench-address-feedback"


def _unique_n() -> str:
    """A large, effectively-unique PR number so /tmp fixtures never collide."""
    return str(10_000_000 + int.from_bytes(os.urandom(3), "big"))


def _run(*args, cwd) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(args), cwd=str(cwd), check=True, capture_output=True, text=True, env=_CLEAN_ENV,
    )


def _build_repo(base: Path) -> Path:
    """A minimal git repo (no remote needed — swe-workbench-sweep-residuals never pushes/fetches)."""
    repo = base / "main_repo"
    _run("git", "init", str(repo), cwd=base)
    _run("git", "config", "user.email", "test@example.com", cwd=repo)
    _run("git", "config", "user.name", "Test", cwd=repo)
    no_hooks = base / ".nohooks"
    no_hooks.mkdir(exist_ok=True)
    _run("git", "config", "core.hooksPath", str(no_hooks), cwd=repo)
    (repo / "README.md").write_text("hello\n")
    _run("git", "add", "README.md", cwd=repo)
    _run("git", "commit", "-m", "init", cwd=repo)
    _run("git", "branch", "-M", "main", cwd=repo)
    return repo


def _rimba_absent_env(fake_home: Path) -> dict:
    """Environment in which resolve-rimba.sh resolves to nothing.

    Strips PATH down to the directories that actually hold `git` (and basic
    system utilities), and points $HOME at an empty fixture dir so the
    `$HOME/.local/bin/rimba` / `$HOME/go/bin/rimba` fallback checks also miss —
    without this, a real rimba install on the dev machine would make the
    "rimba absent" scenario silently untestable.
    """
    git_path = shutil.which("git")
    assert git_path, "git must be resolvable to build/run test fixtures"
    git_dir = os.path.dirname(git_path)
    env = dict(_CLEAN_ENV)
    env["PATH"] = ":".join([git_dir, "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    env["HOME"] = str(fake_home)
    return env


def _run_entrypoint(repo: Path, n: str, env: dict, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), n, *extra],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
    )


def _run_script(repo: Path, n: str, env: dict, *extra: str) -> subprocess.CompletedProcess:
    return _run_impl(
        TMP, _make_state_reaper(TMP), _make_session_reaper(TMP), repo, n, env, *extra
    )


def _make_state_reaper(tmp_base: Path) -> Path:
    reaper = tmp_base / "private-state-reaper"
    reaper.parent.mkdir(parents=True, exist_ok=True)
    reaper.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"tmp_base={shlex.quote(str(tmp_base))}\n"
        "for file in \"$@\"; do\n"
        "  case \"$file\" in\n"
        "    \"$tmp_base\"/swe-workbench-pr-review/*|\"$tmp_base\"/swe-workbench-address-feedback/*) ;;\n"
        "    *) exit 1 ;;\n"
        "  esac\n"
        "done\n"
        "rm -f -- \"$@\"\n"
    )
    reaper.chmod(0o700)
    return reaper


def _make_session_reaper(
    tmp_base: Path,
    swept_count: int = 0,
    scratch: Path | None = None,
    outcome: str | None = "inactive",
    exit_status: int = 0,
) -> Path:
    """A fake reaper; outcome=None omits the outcome line altogether."""
    reaper = tmp_base / f"private-session-reaper-{swept_count}"
    reaper.parent.mkdir(parents=True, exist_ok=True)
    outcome_line = (
        ""
        if outcome is None
        else f"printf 'SESSION_SCRATCH_OUTCOME=%s\\n' {shlex.quote(outcome)}\n"
    )
    if scratch is None:
        reaper.write_text(
            "#!/usr/bin/env bash\n"
            f"printf 'SWEPT_SESSION_FILES={swept_count}\\n'\n"
            f"{outcome_line}"
            f"exit {exit_status}\n"
        )
    else:
        reaper.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f"scratch={shlex.quote(str(scratch))}\n"
            "swept=0\n"
            "shopt -s nullglob dotglob\n"
            "for entry in \"$scratch\"/*; do\n"
            "  rm -rf -- \"$entry\"\n"
            "  swept=$((swept + 1))\n"
            "done\n"
            "printf 'SWEPT_SESSION_FILES=%s\\n' \"$swept\"\n"
            f"{outcome_line}"
        )
    reaper.chmod(0o700)
    return reaper


def _make_private_run_dir_reaper(tmp_base: Path) -> Path:
    reaper = tmp_base / "private-run-dir-reaper"
    reaper.parent.mkdir(parents=True, exist_ok=True)
    reaper.write_text(
        "#!/usr/bin/env bash\n"
        f"source {shlex.quote(str(REAP_RUN_DIR))}\n"
        f"swe_workbench_reap_run_dir_impl {shlex.quote(str(tmp_base))} \"$@\"\n"
    )
    reaper.chmod(0o700)
    return reaper


def _allocate_run_dir(
    tmp_base: Path, reaper: Path, repo: Path, env: dict, *args: str
) -> subprocess.CompletedProcess:
    command = 'source "$1"; shift; swe_workbench_new_run_dir_impl "$@"'
    return subprocess.run(
        [
            "bash",
            "-c",
            command,
            "test-sweep-residuals",
            str(NEW_RUN_DIR),
            str(tmp_base),
            str(reaper),
            *args,
        ],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
    )


def _run_impl(
    tmp_base: Path,
    state_reaper: Path,
    session_reaper: Path,
    repo: Path,
    n: str,
    env: dict,
    *extra: str,
    preexec_fn: Callable[[], None] | None = None,
) -> subprocess.CompletedProcess:
    command = 'source "$1"; shift; swe_workbench_sweep_residuals_impl "$@"'
    return subprocess.run(
        [
            "bash",
            "-c",
            command,
            "test-sweep-residuals",
            str(SCRIPT),
            str(tmp_base),
            str(state_reaper),
            str(session_reaper),
            n,
            *extra,
        ],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
        preexec_fn=preexec_fn,
    )


def _assert_contract(
    result: subprocess.CompletedProcess,
    swept_wt: str,
    swept_sf: str,
    residual_none: str,
    swept_rd: str = "0",
    swept_ssf: str = "0",
    retained_wt: str = "0",
    failed: str = "0",
    retained_sf: str = "0",
    retained_artifacts: str = "0",
    warnings: list[dict[str, str]] | None = None,
) -> None:
    """Retained/failed arguments are counts checked against their result arrays.

    Warnings make rejected control input observable even when it names no artifact.
    """
    expected_warnings = warnings or []
    assert result.returncode == 0, (
        f"Script must always exit 0 (rc={result.returncode})\n"
        f"stdout: {result.stdout!r}\nstderr: {result.stderr!r}"
    )
    payload = json.loads(result.stdout)
    assert payload["schema"] == "swb.sweep-residuals/1"
    assert payload["warnings"] == expected_warnings
    expected_status = "partial" if (
        any(
            int(count) > 0
            for count in (retained_wt, failed, retained_sf, retained_artifacts)
        )
        or expected_warnings
    ) else "ok"
    assert payload["status"] == expected_status, (
        f"expected status={expected_status!r}, got {payload['status']!r}\nFull payload: {payload!r}"
    )
    data = payload["data"]
    actual = {
        "swept_worktrees": data["swept_worktrees"],
        "swept_state_files": data["swept_state_files"],
        "swept_run_dirs": data["swept_run_dirs"],
        "swept_session_files": data["swept_session_files"],
        "retained_worktrees": len(data["retained_worktrees"]),
        "failed_removals": len(data["failed_removals"]),
        "retained_state_files": len(data["retained_state_files"]),
        "retained_artifacts": len(data["retained_artifacts"]),
        "residual_none": data["residual_none"],
    }
    expected = {
        "swept_worktrees": int(swept_wt),
        "swept_state_files": int(swept_sf),
        "swept_run_dirs": int(swept_rd),
        "swept_session_files": int(swept_ssf),
        "retained_worktrees": int(retained_wt),
        "failed_removals": int(failed),
        "retained_state_files": int(retained_sf),
        "retained_artifacts": int(retained_artifacts),
        "residual_none": bool(int(residual_none)),
    }
    assert actual == expected, (
        f"Expected data={expected}, got {actual!r}\n"
        f"Full payload: {payload!r}\nstderr: {result.stderr!r}"
    )


def _branch_exists(repo: Path, branch: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/heads/{branch}"],
        cwd=str(repo), capture_output=True, text=True, env=_CLEAN_ENV,
    )
    return result.returncode == 0


def _cleanup_worktree(repo: Path, wt_path: Path, branch: str | None) -> None:
    subprocess.run(["git", "worktree", "remove", "--force", str(wt_path)],
                    cwd=str(repo), capture_output=True, text=True, env=_CLEAN_ENV)
    if branch:
        subprocess.run(["git", "branch", "-D", branch],
                        cwd=str(repo), capture_output=True, text=True, env=_CLEAN_ENV)
    shutil.rmtree(wt_path, ignore_errors=True)


# ── existence / syntax ───────────────────────────────────────────────────────


def test_script_exists_and_is_executable():
    assert SCRIPT.exists(), f"missing {SCRIPT}"
    assert os.access(SCRIPT, os.X_OK), f"{SCRIPT} must be executable (chmod +x)"


def test_bash_syntax_check():
    result = subprocess.run(
        ["bash", "-n", str(SCRIPT)], capture_output=True, text=True, env=_CLEAN_ENV,
    )
    assert result.returncode == 0, f"bash -n failed:\n{result.stderr}"


# ── reviewer worktree (pr-review-<N>): worktree + branch both reaped ────────


class TestReviewerWorktreeReaped:
    """rimba absent → fallback convention: --detach worktree at the bare-N /tmp
    path, tracking branch pr-review-<N>. Both the worktree and the branch must
    be reaped, since reviewer-flow branches are throwaway detached copies."""

    def test_pr_review_worktree_and_branch_reaped(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        branch = f"pr-review-{n}"
        wt_path = PR_REVIEW_DIR / n

        _run("git", "branch", branch, cwd=repo)
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        _run("git", "worktree", "add", "--detach", str(wt_path), branch, cwd=repo)

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "1", "0", "0")
            assert not wt_path.exists(), "worktree directory must be removed"
            assert not _branch_exists(repo, branch), (
                "pr-review-<N> branch must be force-deleted (throwaway detached copy)"
            )
        finally:
            _cleanup_worktree(repo, wt_path, branch)

    def test_pr_followup_worktree_and_branch_reaped(self, tmp_path):
        """Same contract for the followup flow's bare-N `<N>-followup` fallback path."""
        repo = _build_repo(tmp_path)
        n = _unique_n()
        branch = f"pr-followup-{n}"
        wt_path = PR_REVIEW_DIR / f"{n}-followup"

        _run("git", "branch", branch, cwd=repo)
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        _run("git", "worktree", "add", "--detach", str(wt_path), branch, cwd=repo)

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "1", "0", "0")
            assert not wt_path.exists()
            assert not _branch_exists(repo, branch)
        finally:
            _cleanup_worktree(repo, wt_path, branch)


# ── address-feedback worktree: worktree removed, branch preserved ───────────


class TestAddressFeedbackWorktreePreservesBranch:
    """address-feedback-<N> worktrees check out the PR's real head branch directly
    (not a synthetic label) — that branch must survive, only the worktree goes."""

    def test_address_feedback_worktree_removed_branch_kept(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        pr_head_branch = f"feature/real-pr-head-{n}"
        wt_dir = tmp_path / "wt_parent"
        wt_dir.mkdir()
        wt_path = wt_dir / f"address-feedback-{n}"

        _run("git", "branch", pr_head_branch, cwd=repo)
        _run("git", "worktree", "add", str(wt_path), pr_head_branch, cwd=repo)

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "1", "0", "0")
            assert not wt_path.exists(), "address-feedback worktree must be removed"
            assert _branch_exists(repo, pr_head_branch), (
                "address-feedback's branch is the PR's real head branch — "
                "swe-workbench-sweep-residuals must NEVER `git branch -D` it"
            )
        finally:
            _cleanup_worktree(repo, wt_path, None)
            _run("git", "branch", "-D", pr_head_branch, cwd=repo)


# ── dirty worktree: skipped, never force-removed ─────────────────────────


class TestDirtyWorktreeSkipped:
    """A worktree with uncommitted changes must be skipped, not force-removed.

    Interrupted flows are exactly when uncommitted, local-only work is most
    likely to exist (e.g. a killed session mid-edit, before its own commit
    step) — silently discarding it would be an unrecoverable data-loss bug.
    """

    def test_dirty_pr_review_worktree_skipped_not_removed(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        branch = f"pr-review-{n}"
        wt_path = PR_REVIEW_DIR / n

        _run("git", "branch", branch, cwd=repo)
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        _run("git", "worktree", "add", "--detach", str(wt_path), branch, cwd=repo)
        (wt_path / "uncommitted.txt").write_text("local-only work\n")

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            # This is the ticket's headline bug: a dirty worktree that is
            # correctly skipped (not force-removed) must still be counted —
            # RESIDUAL_NONE must NOT be 1 just because nothing was swept.
            _assert_contract(result, "0", "0", "0", retained_wt="1")
            assert wt_path.exists(), "dirty worktree must NOT be force-removed"
            assert (wt_path / "uncommitted.txt").exists(), (
                "uncommitted file must survive — this is the data-loss guard"
            )
            assert _branch_exists(repo, branch), (
                "branch must survive when its worktree is skipped as dirty"
            )
            assert "uncommitted" in result.stderr.lower() or "dirty" in result.stderr.lower(), (
                f"a dirty-skip warning must be printed to stderr, got: {result.stderr!r}"
            )
            # The actual capability gain of the envelope migration: retained_worktrees
            # carries which path and why, not just a bare count.
            retained = json.loads(result.stdout)["data"]["retained_worktrees"]
            assert retained == [{"path": str(wt_path), "reason": "1 uncommitted change(s)"}], retained
        finally:
            _cleanup_worktree(repo, wt_path, branch)


# ── FAILED_REMOVALS: a genuinely-attempted-but-failed removal is counted ────


class TestFailedRemovalCounted:
    """FAILED_REMOVALS must go nonzero when a removal is actually attempted and
    actually fails — every other test in this file only proves the counter
    stays 0 in the happy path. Denying write permission on the worktree
    directory itself makes both `git worktree remove --force` and the
    swe-workbench-clean-ephemeral fallback unable to unlink its contents
    (POSIX: removing an entry needs write+execute on its *containing*
    directory), so the directory survives both attempts — this is portable
    across Linux and macOS (no OS-specific immutable-flag mechanism needed).
    """

    def test_worktree_removal_failure_is_counted(self, tmp_path):
        if os.geteuid() == 0:
            pytest.skip("permission-denial is not enforceable when running as root")

        repo = _build_repo(tmp_path)
        n = _unique_n()
        branch = f"pr-review-{n}"
        wt_path = PR_REVIEW_DIR / n

        _run("git", "branch", branch, cwd=repo)
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        _run("git", "worktree", "add", "--detach", str(wt_path), branch, cwd=repo)
        os.chmod(wt_path, 0o555)

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", "0", "0", failed="1")
            assert wt_path.exists(), (
                "removal must have genuinely failed — the worktree directory "
                "must still be present on disk"
            )
            failed_removals = json.loads(result.stdout)["data"]["failed_removals"]
            assert failed_removals == [{"path": str(wt_path), "reason": "worktree removal failed"}], failed_removals
        finally:
            os.chmod(wt_path, 0o755)
            _cleanup_worktree(repo, wt_path, branch)


# ── no residual found ─────────────────────────────────────────────────────


def test_impl_reaps_artifacts_under_its_injected_tmp_base(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_tmp = tmp_path / "private-tmp"
    run_dir = private_tmp / "swe-workbench-run" / f"pr-review-{n}-a1b2c3"
    run_dir.mkdir(parents=True)
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = _run_impl(
        private_tmp,
        _make_state_reaper(private_tmp),
        _make_session_reaper(private_tmp),
        repo,
        n,
        env,
    )

    _assert_contract(result, "0", "0", "0", swept_rd="1")
    assert not run_dir.exists()


def test_impl_includes_the_injected_session_reaper_count(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_tmp = tmp_path / "private-tmp"
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = _run_impl(
        private_tmp,
        _make_state_reaper(private_tmp),
        _make_session_reaper(private_tmp, 2),
        repo,
        n,
        env,
    )

    _assert_contract(result, "0", "0", "0", swept_ssf="2")


def test_no_residual_reports_clean(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()  # nothing on disk is keyed to this N
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = _run_script(repo, n, env)
    _assert_contract(result, "0", "0", "1")


def test_entrypoint_does_not_accept_a_tmp_root_option(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_state_file = tmp_path / "private-tmp" / "swe-workbench-pr-review" / f"{n}.json"
    private_state_file.parent.mkdir(parents=True)
    private_state_file.write_text("{}")
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = _run_entrypoint(repo, n, env, "--tmp-root", str(tmp_path / "private-tmp"))

    _assert_contract(result, "0", "0", "1")
    assert private_state_file.exists()


def test_entrypoint_ignores_tmpdir_for_cleanup(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    tmpdir_state_file = tmp_path / "tmpdir" / "swe-workbench-pr-review" / f"{n}.json"
    tmpdir_state_file.parent.mkdir(parents=True)
    tmpdir_state_file.write_text("{}")
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)
    env["TMPDIR"] = str(tmp_path / "tmpdir")

    result = _run_entrypoint(repo, n, env)

    _assert_contract(result, "0", "0", "1")
    assert tmpdir_state_file.exists()


def test_entrypoint_emits_partial_envelope_when_state_reaper_is_unavailable(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    isolated_script = tmp_path / "isolated" / SCRIPT.name
    isolated_script.parent.mkdir()
    shutil.copy(SCRIPT, isolated_script)
    isolated_script.chmod(0o700)
    session_reaper = isolated_script.parent / "swe-workbench-reap-session-scratch"
    shutil.copy(ROOT / "bin" / session_reaper.name, session_reaper)
    session_reaper.chmod(0o700)
    repo_scope_helper = isolated_script.parent / "swe-workbench-repo-scope"
    shutil.copy(ROOT / "bin" / repo_scope_helper.name, repo_scope_helper)
    repo_scope_helper.chmod(0o700)
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = subprocess.run(
        ["bash", str(isolated_script), n],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
    )

    _assert_contract(result, "0", "0", "0", failed="1")
    assert json.loads(result.stdout)["data"]["failed_removals"] == [
        {
            "path": str(isolated_script.parent / "swe-workbench-clean-state-files"),
            "reason": "state file reaper unavailable",
        }
    ]


@pytest.mark.parametrize("helper_state", ["missing", "not-executable"])
def test_impl_fails_closed_when_repo_scope_helper_is_unavailable(tmp_path, helper_state):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_tmp = tmp_path / "private-tmp"
    state_file = private_tmp / "swe-workbench-pr-review" / f"{n}.json"
    state_file.parent.mkdir(parents=True)
    state_file.write_text("{}")
    isolated_script = tmp_path / "isolated" / SCRIPT.name
    isolated_script.parent.mkdir()
    shutil.copy(SCRIPT, isolated_script)
    isolated_script.chmod(0o700)
    helper = isolated_script.parent / "swe-workbench-repo-scope"
    if helper_state == "not-executable":
        shutil.copy(ROOT / "bin" / helper.name, helper)
        helper.chmod(0o600)
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)
    command = 'source "$1"; shift; swe_workbench_sweep_residuals_impl "$@"'

    result = subprocess.run(
        [
            "bash",
            "-c",
            command,
            "test-sweep-residuals",
            str(isolated_script),
            str(private_tmp),
            str(_make_state_reaper(private_tmp)),
            str(_make_session_reaper(private_tmp)),
            n,
        ],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
    )

    _assert_contract(result, "0", "0", "0", failed="1")
    assert state_file.exists(), "an unavailable scope helper must prevent every deletion"
    assert json.loads(result.stdout)["data"]["failed_removals"] == [
        {"path": str(helper), "reason": "repository scope helper unavailable"}
    ]


def test_entrypoint_reports_failed_run_dir_when_packaged_reaper_is_missing(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    isolated_script = tmp_path / "isolated" / SCRIPT.name
    isolated_script.parent.mkdir()
    shutil.copy(SCRIPT, isolated_script)
    isolated_script.chmod(0o700)
    for helper_name in (
        "swe-workbench-clean-state-files",
        "swe-workbench-reap-session-scratch",
        "swe-workbench-repo-scope",
    ):
        helper = isolated_script.parent / helper_name
        shutil.copy(ROOT / "bin" / helper_name, helper)
        helper.chmod(0o700)
    run_dir = Path("/tmp") / "swe-workbench-run" / f"pr-review-{n}-a1b2c3"
    run_dir.mkdir(parents=True)
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    try:
        result = subprocess.run(
            ["bash", str(isolated_script), n],
            cwd=str(repo),
            capture_output=True,
            text=True,
            env=env,
        )

        _assert_contract(result, "0", "0", "0", failed="1")
        assert run_dir.exists(), "a missing packaged reaper must not delete the run dir"
        assert json.loads(result.stdout)["data"]["failed_removals"] == [
            {"path": str(run_dir.resolve()), "reason": "run dir removal failed"}
        ]
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def test_sourced_impl_help_reads_the_script_header(tmp_path):
    repo = _build_repo(tmp_path)
    private_tmp = tmp_path / "private-tmp"
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)
    command = 'source "$1"; shift; swe_workbench_sweep_residuals_impl "$@"'

    result = subprocess.run(
        [
            "bash",
            "-c",
            command,
            "test-sweep-residuals",
            str(SCRIPT),
            str(private_tmp),
            str(_make_state_reaper(private_tmp)),
            str(_make_session_reaper(private_tmp)),
            "--help",
        ],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert "Usage: swe-workbench-sweep-residuals" in result.stdout


# ── bad argument → clean contract, exit 0 ────────────────────────────────


@pytest.mark.parametrize("bad_arg", ["", "abc", "-5", "12.3", "12abc", "1 2", " 12"])
def test_non_integer_arg_emits_clean_contract(tmp_path, bad_arg):
    repo = _build_repo(tmp_path)
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = _run_script(repo, bad_arg, env)
    _assert_contract(result, "0", "0", "1")


def test_missing_arg_emits_clean_contract(tmp_path):
    repo = _build_repo(tmp_path)
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = subprocess.run(["bash", str(SCRIPT)], cwd=str(repo), capture_output=True, text=True, env=env)
    _assert_contract(result, "0", "0", "1")


# ── state-file reap ──────────────────────────────────────────────────────


class TestStateFileReap:
    """A unique high N so these never collide with a concurrent real invocation
    or another test run's leftovers under the shared /tmp/swe-workbench-* dirs."""

    def test_all_known_state_files_reaped(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        ADDR_FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)

        candidates = [
            PR_REVIEW_DIR / f"{n}.json",
            PR_REVIEW_DIR / f"{n}-followup.json",
            PR_REVIEW_DIR / f"{n}-post-threads-general.json",  # nullglob-scoped pattern
            PR_REVIEW_DIR / f"{n}-post-threads-followup.json",  # a second CALLER_TAG
            ADDR_FEEDBACK_DIR / f"{n}.json",
            ADDR_FEEDBACK_DIR / f"{n}-threads.json",
            ADDR_FEEDBACK_DIR / f"{n}-pr-comments.json",
            ADDR_FEEDBACK_DIR / f"{n}-triage.json",
        ]
        for f in candidates:
            f.write_text("{}")

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", str(len(candidates)), "0")
            for f in candidates:
                assert not f.exists(), f"{f} must be reaped"
        finally:
            for f in candidates:
                f.unlink(missing_ok=True)

    def test_unrelated_n_state_files_untouched(self, tmp_path):
        """Sweeping PR N must not touch another PR's state files."""
        repo = _build_repo(tmp_path)
        n = _unique_n()
        other_n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        other_file = PR_REVIEW_DIR / f"{other_n}.json"
        other_file.write_text("{}")

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", "0", "1")
            assert other_file.exists(), "an unrelated PR's state file must survive"
        finally:
            other_file.unlink(missing_ok=True)


# ── Block C: run-dir orphans ─────────────────────────────────────────────


RUN_ROOT = TMP / "swe-workbench-run"


class TestRunDirOrphanReap:
    """<N>-keyed by the run-dir naming convention itself — same safety argument
    as Blocks A/B: Step 2 already proved #N is MERGED before this script runs."""

    def test_orphaned_run_dir_reaped(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        run_dir = RUN_ROOT / f"pr-review-{n}-a1b2c3"
        run_dir.mkdir()
        (run_dir / "leftover.json").write_text("{}")

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", "0", "0", swept_rd="1")
            assert not run_dir.exists(), "orphaned run dir must be reaped"
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)

    def test_multiple_run_dirs_for_same_pr_all_reaped(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        d1 = RUN_ROOT / f"pr-review-{n}-a1b2c3"
        d2 = RUN_ROOT / f"review-security-{n}-d4e5f6"
        d1.mkdir()
        d2.mkdir()

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", "0", "0", swept_rd="2")
            assert not d1.exists()
            assert not d2.exists()
        finally:
            shutil.rmtree(d1, ignore_errors=True)
            shutil.rmtree(d2, ignore_errors=True)

    def test_unrelated_n_run_dir_untouched(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        other_n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        other_dir = RUN_ROOT / f"pr-review-{other_n}-d4e5f6"
        other_dir.mkdir()

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", "0", "1")
            assert other_dir.exists(), "an unrelated PR's run dir must survive"
        finally:
            shutil.rmtree(other_dir, ignore_errors=True)


# ── Block D: session scratchpad (NOT <N>-keyed — that is the point, AC4) ────


UID_ROOT = TMP / f"claude-{os.getuid()}"
FAKE_SS_PROJECT = "pytest-sweep-residuals-scratch-fixture"
FAKE_SS_SESSION_ID = "bbbbbbbb-cccc-dddd-eeee-ffffffffffff"


@pytest.fixture(autouse=True)
def _isolate_tmp_artifacts(tmp_path, monkeypatch):
    tmp_base = tmp_path / "sweep-tmp"
    tmp_base.mkdir()
    monkeypatch.setattr(sys.modules[__name__], "TMP", tmp_base)
    monkeypatch.setattr(
        sys.modules[__name__], "PR_REVIEW_DIR", tmp_base / "swe-workbench-pr-review"
    )
    monkeypatch.setattr(
        sys.modules[__name__], "ADDR_FEEDBACK_DIR", tmp_base / "swe-workbench-address-feedback"
    )
    monkeypatch.setattr(sys.modules[__name__], "RUN_ROOT", tmp_base / "swe-workbench-run")
    monkeypatch.setattr(sys.modules[__name__], "UID_ROOT", tmp_base / f"claude-{os.getuid()}")


class TestSessionScratchpadReap:
    def test_session_scratchpad_contents_reaped_directory_preserved(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        scratch = UID_ROOT / FAKE_SS_PROJECT / FAKE_SS_SESSION_ID / "scratchpad"
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / "existing_commit.diff").write_text("x")
        (scratch / "pr_body.md").write_text("x")

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            env["CLAUDE_CODE_SESSION_ID"] = FAKE_SS_SESSION_ID
            result = _run_impl(
                TMP,
                _make_state_reaper(TMP),
                _make_session_reaper(TMP, scratch=scratch),
                repo,
                n,
                env,
            )

            _assert_contract(result, "0", "0", "0", swept_ssf="2")
            assert scratch.exists(), "the scratchpad directory itself must survive"
            assert list(scratch.iterdir()) == []
        finally:
            shutil.rmtree(UID_ROOT / FAKE_SS_PROJECT, ignore_errors=True)

    def test_no_session_id_env_is_noop(self, tmp_path):
        """CLAUDE_CODE_SESSION_ID is stripped from _CLEAN_ENV — this is the default
        environment every other test in this file already runs under."""
        repo = _build_repo(tmp_path)
        n = _unique_n()
        env = _rimba_absent_env(tmp_path / "fake_home")
        (tmp_path / "fake_home").mkdir(exist_ok=True)

        result = _run_script(repo, n, env)
        _assert_contract(result, "0", "0", "1")


SESSION_SCRATCH_WARNING = {
    "code": "session_scratch_unresolved",
    "message": (
        "session scratchpad could not be resolved; "
        "its contents were left in place (cleanup continued)"
    ),
}


SESSION_SCRATCH_INCOMPLETE_WARNING = {
    "code": "session_scratch_incomplete",
    "message": (
        "some session scratchpad entries could not be removed (cleanup continued)"
    ),
}


class TestSessionScratchOutcomeWarning:
    def _sweep(self, tmp_path, n, **reaper_options) -> subprocess.CompletedProcess:
        repo = _build_repo(tmp_path)
        env = _rimba_absent_env(tmp_path / "fake_home")
        (tmp_path / "fake_home").mkdir(exist_ok=True)
        return _run_impl(
            TMP,
            _make_state_reaper(TMP),
            _make_session_reaper(TMP, **reaper_options),
            repo,
            n,
            env,
        )

    @pytest.mark.parametrize(
        "reaper_options",
        [
            {"outcome": "unresolved"},
            {"outcome": None},
            {"outcome": ""},
            {"outcome": "something-new"},
            {"outcome": "resolved", "exit_status": 1},
        ],
    )
    def test_unchecked_scratchpad_warns_and_cleanup_continues(
        self, tmp_path, reaper_options
    ):
        n = _unique_n()
        run_dir = RUN_ROOT / f"pr-review-{n}-a1b2c3"
        run_dir.mkdir(parents=True)

        result = self._sweep(tmp_path, n, **reaper_options)

        _assert_contract(
            result, "0", "0", "0", swept_rd="1", warnings=[SESSION_SCRATCH_WARNING]
        )
        assert not run_dir.exists()

    @pytest.mark.parametrize("outcome", ["resolved", "inactive", "unsupported"])
    def test_accounted_for_outcomes_do_not_warn(self, tmp_path, outcome):
        result = self._sweep(tmp_path, _unique_n(), outcome=outcome)

        _assert_contract(result, "0", "0", "1")

    @pytest.mark.parametrize("swept_count", [0, 2])
    def test_entries_left_behind_are_never_reported_clean(
        self, tmp_path, swept_count
    ):
        result = self._sweep(
            tmp_path, _unique_n(), swept_count=swept_count, outcome="incomplete"
        )

        _assert_contract(
            result,
            "0",
            "0",
            "0",
            swept_ssf=str(swept_count),
            warnings=[SESSION_SCRATCH_INCOMPLETE_WARNING],
        )

    def test_swept_count_is_read_from_two_line_output(self, tmp_path):
        result = self._sweep(tmp_path, _unique_n(), swept_count=3, outcome="resolved")

        _assert_contract(result, "0", "0", "0", swept_ssf="3")

    @pytest.mark.parametrize(
        ("env_overrides", "warnings"),
        [
            ({"CLAUDE_CODE_SESSION_ID": FAKE_SS_SESSION_ID}, [SESSION_SCRATCH_WARNING]),
            ({"PI_SESSION_ID": "0198f6b8-example"}, []),
            ({}, []),
        ],
    )
    def test_packaged_reaper_and_adapters_end_to_end(
        self, tmp_path, env_overrides, warnings
    ):
        repo = _build_repo(tmp_path)
        env = _rimba_absent_env(tmp_path / "fake_home")
        (tmp_path / "fake_home").mkdir(exist_ok=True)
        env.update(env_overrides)

        # The entrypoint, not _run_script: that one substitutes a fake session reaper.
        result = _run_entrypoint(repo, _unique_n(), env)

        _assert_contract(
            result, "0", "0", "0" if warnings else "1", warnings=warnings
        )


# ── specialist-review artifact coverage (PR-mode /swe-workbench:review) ─────
#
# commands/review.md's postable specialist modes each create their own
# mode-scoped preflight state file, rimba worktree label, and direct-Git
# fallback worktree — none of which the pre-fix script's allowlists knew
# about (only the Block C run-dir class was transitively covered, because its
# glob happens to also match review-<mode>-<N>-??????).

SPECIALIST_MODES = ["security", "accessibility", "dependency", "performance", "tests", "ux"]
INVALID_REPO_WARNING = {
    "code": "invalid_repo_scope",
    "message": "explicit --repo is invalid; cleanup skipped",
}


class TestSpecialistStateFileReap:
    @pytest.mark.parametrize("mode", SPECIALIST_MODES)
    def test_specialist_state_file_reaped(self, tmp_path, mode):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        state_file = PR_REVIEW_DIR / f"{n}-review-{mode}.json"
        state_file.write_text("{}")

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", "1", "0")
            assert not state_file.exists(), f"{state_file} must be reaped"
        finally:
            state_file.unlink(missing_ok=True)


class TestSpecialistWorktreeReapedViaPorcelain:
    """The rimba-label path (basename == 'review-<mode>-<N>') is discoverable
    by the porcelain scan directly — no fallback-path lookup needed."""

    @pytest.mark.parametrize("mode", SPECIALIST_MODES)
    def test_specialist_worktree_and_branch_reaped(self, tmp_path, mode):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        branch = f"review-{mode}-{n}"
        wt_dir = tmp_path / "specialist_wt_parent"
        wt_dir.mkdir(exist_ok=True)
        wt_path = wt_dir / branch

        _run("git", "worktree", "add", "-b", branch, str(wt_path), cwd=repo)

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "1", "0", "0")
            assert not wt_path.exists(), "specialist worktree must be removed"
            assert not _branch_exists(repo, branch), (
                "specialist review branches are throwaway copies — must be force-deleted"
            )
        finally:
            _cleanup_worktree(repo, wt_path, branch)


class TestSpecialistDirectGitFallbackWorktreeReaped:
    """rimba-absent fallback convention (commands/review.md Step 2): the worktree
    is checked out --detach at /tmp/swe-workbench-pr-review/<mode>-<N> — its
    basename does not match the review-<mode>-<N> label, so only the fallback
    literal-path check (not the porcelain scan) can find it."""

    @pytest.mark.parametrize("mode", SPECIALIST_MODES)
    def test_specialist_fallback_worktree_and_branch_reaped(self, tmp_path, mode):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        branch = f"review-{mode}-{n}"
        wt_path = PR_REVIEW_DIR / f"{mode}-{n}"

        _run("git", "branch", branch, cwd=repo)
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        _run("git", "worktree", "add", "--detach", str(wt_path), branch, cwd=repo)

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "1", "0", "0")
            assert not wt_path.exists(), "specialist fallback worktree must be removed"
            assert not _branch_exists(repo, branch)
        finally:
            _cleanup_worktree(repo, wt_path, branch)


class TestSpecialistDirtyWorktreeRetained:
    def test_dirty_specialist_worktree_retained_and_counted(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        mode = "security"
        branch = f"review-{mode}-{n}"
        wt_path = PR_REVIEW_DIR / f"{mode}-{n}"

        _run("git", "branch", branch, cwd=repo)
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        _run("git", "worktree", "add", "--detach", str(wt_path), branch, cwd=repo)
        (wt_path / "uncommitted.txt").write_text("local-only work\n")

        try:
            env = _rimba_absent_env(tmp_path / "fake_home")
            (tmp_path / "fake_home").mkdir(exist_ok=True)
            result = _run_script(repo, n, env)

            _assert_contract(result, "0", "0", "0", retained_wt="1")
            assert wt_path.exists(), "dirty specialist worktree must NOT be force-removed"
            assert _branch_exists(repo, branch)
        finally:
            _cleanup_worktree(repo, wt_path, branch)


def test_unrelated_pr_specialist_artifacts_untouched(tmp_path):
    """Sweeping PR N must not touch another PR's specialist-mode artifacts."""
    repo = _build_repo(tmp_path)
    n = _unique_n()
    other_n = _unique_n()
    mode = "ux"
    PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)

    other_state_file = PR_REVIEW_DIR / f"{other_n}-review-{mode}.json"
    other_state_file.write_text("{}")

    other_branch = f"review-{mode}-{other_n}"
    other_wt_path = PR_REVIEW_DIR / f"{mode}-{other_n}"
    _run("git", "branch", other_branch, cwd=repo)
    _run("git", "worktree", "add", "--detach", str(other_wt_path), other_branch, cwd=repo)

    try:
        env = _rimba_absent_env(tmp_path / "fake_home")
        (tmp_path / "fake_home").mkdir(exist_ok=True)
        result = _run_script(repo, n, env)

        _assert_contract(result, "0", "0", "1")
        assert other_state_file.exists(), "an unrelated PR's specialist state file must survive"
        assert other_wt_path.exists(), "an unrelated PR's specialist worktree must survive"
        assert _branch_exists(repo, other_branch)
    finally:
        other_state_file.unlink(missing_ok=True)
        _cleanup_worktree(repo, other_wt_path, other_branch)


def test_specialist_modes_match_review_md_postable_list():
    """Drift guard: the script's SPECIALIST_MODES must match commands/review.md's
    postable-mode list. Adding a 7th postable mode there without updating the
    script must fail here rather than silently re-opening the coverage gap this
    ticket closed.
    """
    script_text = SCRIPT.read_text()
    match = re.search(r"SPECIALIST_MODES=\(([^)]*)\)", script_text)
    assert match, "bin/swe-workbench-sweep-residuals must declare SPECIALIST_MODES=(...)"
    script_modes = match.group(1).split()

    review_text = REVIEW_MD.read_text()
    postable_match = re.search(r"postable specialist value \(([^)]*)\)", review_text)
    assert postable_match, (
        "commands/review.md must name the postable specialist value list in parentheses"
    )
    review_modes = [m.strip() for m in postable_match.group(1).split(",")]

    assert script_modes == review_modes, (
        f"SPECIALIST_MODES={script_modes} in bin/swe-workbench-sweep-residuals must match "
        f"commands/review.md's postable specialist list {review_modes}"
    )


# ── envelope round-trip (replaces the old eval-safety test class; production pattern
#    is now RESULT=$(sweep-residuals <N> | result-check swb.sweep-residuals/1) || exit 1) ──


def test_envelope_round_trips_through_result_check(tmp_path):
    """stdout must be a bare JSON envelope — no `eval`-able KEY=VALUE lines, and it
    must validate cleanly against the checker's registered schema."""
    repo = _build_repo(tmp_path)
    n = _unique_n()
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = _run_script(repo, n, env)
    assert result.returncode == 0, result.stderr

    checker = ROOT / "bin" / "swe-workbench-result-check"
    checked = subprocess.run(
        [sys.executable, str(checker), "swb.sweep-residuals/1"],
        input=result.stdout, capture_output=True, text=True, env=dict(_CLEAN_ENV),
    )
    assert checked.returncode == 0, checked.stderr
    assert json.loads(checked.stdout) == json.loads(result.stdout)


def test_stdout_contains_no_eval_able_key_value_lines(tmp_path):
    """Regression lock for the migration itself — a stray `KEY=VALUE` line surviving
    in stdout would silently re-open the eval-injection hazard this ticket closes."""
    repo = _build_repo(tmp_path)
    n = _unique_n()
    env = _rimba_absent_env(tmp_path / "fake_home")
    (tmp_path / "fake_home").mkdir(exist_ok=True)

    result = _run_script(repo, n, env)
    assert result.returncode == 0, result.stderr
    assert not re.search(r"^[A-Z_]+=", result.stdout, re.MULTILINE), (
        f"stdout must be a bare JSON envelope, no shell KEY=VALUE lines: {result.stdout!r}"
    )


# ── Repo-scoped dual-read sweep ──────────────────────────────


def _build_scoped_repo(base: Path, origin_url: str = "https://github.com/octocat/widgets.git") -> Path:
    """A repo whose origin remote is a github URL, so the sweep resolves a slug
    and runs in scoped mode."""
    repo = _build_repo(base)
    _run("git", "remote", "add", "origin", origin_url, cwd=repo)
    return repo


def _scoped_env(tmp_path: Path) -> dict:
    (tmp_path / "fake_home").mkdir(exist_ok=True)
    return _rimba_absent_env(tmp_path / "fake_home")


class TestRepoScopedStateFileSweep:
    def test_scoped_sweeps_own_slugged_files_and_leaves_foreign_slugged(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        own = PR_REVIEW_DIR / f"7-octocat-widgets-{n}.json"
        foreign = PR_REVIEW_DIR / f"other-repo-{n}.json"
        own.write_text("{}")
        foreign.write_text("{}")
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "1", "0")
            assert not own.exists()
            assert foreign.exists(), "a foreign repo's slugged state file must never be touched"
            retained = json.loads(result.stdout)["data"]["retained_state_files"]
            assert retained == [], retained
        finally:
            own.unlink(missing_ok=True)
            foreign.unlink(missing_ok=True)

    def test_scoped_sweep_reaps_the_submit_retry_file_of_its_own_repo_only(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        own = [
            PR_REVIEW_DIR / f"7-octocat-widgets-{n}-general-submit-retry.json",
            PR_REVIEW_DIR / f"7-octocat-widgets-{n}-followup-submit-retry.json",
        ]
        foreign = PR_REVIEW_DIR / f"other-repo-{n}-general-submit-retry.json"
        for path in own:
            path.write_text("{}")
        foreign.write_text("{}")
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "2", "0")
            assert not any(path.exists() for path in own), (
                "a leftover retry file, whatever its caller tag, is a residual once the PR is merged"
            )
            assert foreign.exists(), "a foreign repo's retry file must never be touched"
        finally:
            for path in (*own, foreign):
                path.unlink(missing_ok=True)

    def test_explicit_repo_state_scope_overrides_mismatching_origin(self, tmp_path):
        repo = _build_scoped_repo(
            tmp_path, "https://github.com/unrelated/project.git"
        )
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        own = PR_REVIEW_DIR / f"7-octocat-widgets-{n}.json"
        own.write_text("{}")
        try:
            result = _run_script(
                repo, n, _scoped_env(tmp_path), "--repo", "octocat/widgets"
            )
            _assert_contract(result, "0", "1", "0")
            assert not own.exists()
        finally:
            own.unlink(missing_ok=True)

    def test_legacy_preflight_url_foreign_retained(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        f = PR_REVIEW_DIR / f"{n}.json"
        f.write_text(json.dumps({"url": "https://github.com/other/repo/pull/" + n}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", retained_sf="1")
            assert f.exists()
            retained = json.loads(result.stdout)["data"]["retained_state_files"]
            assert retained == [{"path": str(f), "reason": retained[0]["reason"]}]
            assert "another repository" in retained[0]["reason"]
        finally:
            f.unlink(missing_ok=True)

    def test_legacy_preflight_url_ours_swept(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        f = PR_REVIEW_DIR / f"{n}.json"
        f.write_text(json.dumps({"url": f"https://github.com/octocat/widgets/pull/{n}"}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "1", "0")
            assert not f.exists()
        finally:
            f.unlink(missing_ok=True)

    def test_legacy_preflight_url_ours_swept_hyphenated_repo_name(self, tmp_path):
        """_url_scope_slug delegates to swe-workbench-repo-scope itself now —
        this pins that a repo name containing a hyphen (this repo's own name
        is a real-world instance) is recognized as attributable, which a
        reimplemented `\\1-\\2` join previously failed for any hyphenated
        owner/repo, since it never agreed with escape_owner_repo's actual
        slug encoding."""
        repo = _build_scoped_repo(tmp_path, "https://github.com/lugassawan/swe-workbench.git")
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        f = PR_REVIEW_DIR / f"{n}.json"
        f.write_text(json.dumps({"url": f"https://github.com/lugassawan/swe-workbench/pull/{n}"}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "1", "0")
            assert not f.exists(), "hyphenated-name owner/repo must still be recognized as our own"
        finally:
            f.unlink(missing_ok=True)

    def test_legacy_headrefoid_fingerprint(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        match = PR_REVIEW_DIR / f"{n}.json"
        mismatch = PR_REVIEW_DIR / f"{n}-followup.json"
        match.write_text(json.dumps({"headRefOid": "a" * 40}))
        mismatch.write_text(json.dumps({"headRefOid": "b" * 40}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path), "--head-sha", "a" * 40)
            _assert_contract(result, "0", "1", "0", retained_sf="1")
            assert not match.exists()
            assert mismatch.exists()
        finally:
            match.unlink(missing_ok=True)
            mismatch.unlink(missing_ok=True)

    def test_legacy_triage_always_retained(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        ADDR_FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
        f = ADDR_FEEDBACK_DIR / f"{n}-triage.json"
        f.write_text(json.dumps({"123": "ADDRESSED"}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", retained_sf="1")
            assert f.exists(), "legacy triage carries user decisions — always retained"
            retained = json.loads(result.stdout)["data"]["retained_state_files"]
            assert "triage" in retained[0]["reason"]
        finally:
            f.unlink(missing_ok=True)

    def test_legacy_pr_comments_repository_url_attribution(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        ADDR_FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
        ours = ADDR_FEEDBACK_DIR / f"{n}-pr-comments.json"
        theirs = ADDR_FEEDBACK_DIR / f"{n}-threads.json"  # pairing probe: foreign sibling below
        ours.write_text(json.dumps([{"id": 1, "repository_url": "https://api.github.com/repos/octocat/widgets"}]))
        theirs.write_text("[]")
        # Foreign sibling preflight JSON in the threads file's OWN directory:
        # itself retained AND retains the threads file via set-pairing.
        sibling = ADDR_FEEDBACK_DIR / f"{n}.json"
        sibling.write_text(json.dumps({"url": f"https://github.com/other/repo/pull/{n}"}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "1", "0", retained_sf="2")
            assert not ours.exists()
            assert theirs.exists(), "threads paired with a foreign same-directory sibling must be retained"
            assert sibling.exists()
        finally:
            ours.unlink(missing_ok=True)
            theirs.unlink(missing_ok=True)
            sibling.unlink(missing_ok=True)

    def test_legacy_worktree_receipt_attributed_by_path_remote(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        ADDR_FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
        ours = ADDR_FEEDBACK_DIR / f"{n}-worktree.json"
        theirs = ADDR_FEEDBACK_DIR / f"{n}-pr-comments.json"
        # own receipt points at a worktree of the scoped repo
        own_wt = tmp_path / "own_wt"
        _run("git", "worktree", "add", "--detach", str(own_wt), "main", cwd=repo)
        ours.write_text(json.dumps({"path": str(own_wt), "branch": "b", "created": "true"}))
        # theirs: empty-array pr-comments has no repository_url -> not attributable
        theirs.write_text("[]")
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "1", "0", retained_sf="1")
            assert not ours.exists()
            assert theirs.exists()
        finally:
            ours.unlink(missing_ok=True)
            theirs.unlink(missing_ok=True)
            _run("git", "worktree", "remove", "--force", str(own_wt), cwd=repo)


class TestRepoScopedRunDirSweep:
    def test_allocator_and_sweeper_share_explicit_scope_across_mismatching_origins(
        self, tmp_path
    ):
        allocator_base = tmp_path / "allocator"
        sweeper_base = tmp_path / "sweeper"
        allocator_base.mkdir()
        sweeper_base.mkdir()
        allocator_repo = _build_scoped_repo(
            allocator_base, "https://github.com/fork/widgets.git"
        )
        sweeper_repo = _build_scoped_repo(
            sweeper_base, "https://github.com/unrelated/project.git"
        )
        n = _unique_n()
        env = _scoped_env(tmp_path)
        allocated = _allocate_run_dir(
            TMP,
            _make_private_run_dir_reaper(TMP),
            allocator_repo,
            env,
            "pr-followup",
            n,
            "--repo",
            "octocat/widgets",
        )
        assert allocated.returncode == 0, allocated.stderr
        run_dir = Path(allocated.stdout.strip())
        try:
            result = _run_script(
                sweeper_repo, n, env, "--repo", "octocat/widgets"
            )
            _assert_contract(result, "0", "0", "0", swept_rd="1")
            assert not run_dir.exists()
            assert json.loads(result.stdout)["data"]["retained_artifacts"] == []
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)

    def test_scoped_glob_only_reaps_own_slug(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        own = RUN_ROOT / f"pr-review-7-octocat-widgets-{n}-a1b2c3"
        foreign = RUN_ROOT / f"pr-review-other-repo-{n}-b2c3d4"
        legacy = RUN_ROOT / f"pr-review-{n}-c3d4e5"
        for d in (own, foreign, legacy):
            d.mkdir()
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(
                result, "0", "0", "0", swept_rd="1", retained_artifacts="1"
            )
            assert not own.exists()
            assert foreign.exists(), "foreign repo's run dir must not be reaped by a scoped sweep"
            assert legacy.exists(), "unattributable legacy run dir must be retained"
            assert json.loads(result.stdout)["data"]["retained_artifacts"] == [
                {
                    "path": str(legacy.resolve()),
                    "reason": "legacy run dir is not attributable to the scoped repository",
                }
            ]
        finally:
            for d in (own, foreign, legacy):
                shutil.rmtree(d, ignore_errors=True)

    def test_scoped_sweep_reports_legacy_followup_dir_without_deleting(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        legacy = RUN_ROOT / f"pr-followup-{n}-a1b2c3"
        legacy.mkdir(parents=True)
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", retained_artifacts="1")
            assert legacy.exists()
            assert json.loads(result.stdout)["data"]["retained_artifacts"] == [
                {
                    "path": str(legacy.resolve()),
                    "reason": "legacy run dir is not attributable to the scoped repository",
                }
            ]

            shutil.rmtree(legacy)
            rerun = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(rerun, "0", "0", "1")
        finally:
            shutil.rmtree(legacy, ignore_errors=True)

    def test_scoped_sweep_reports_address_feedback_legacy_run_dir(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        legacy = RUN_ROOT / f"address-feedback-{n}-a1b2c3"
        legacy.mkdir(parents=True)
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", retained_artifacts="1")
            assert legacy.exists()
        finally:
            shutil.rmtree(legacy, ignore_errors=True)

    def test_scoped_sweep_ignores_unsafe_or_unrelated_legacy_run_dirs(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        other_n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        target = tmp_path / "target"
        target.mkdir()
        symlink = RUN_ROOT / f"pr-followup-{n}-a1b2c3"
        symlink.symlink_to(target, target_is_directory=True)
        malformed = RUN_ROOT / f"pr-followup-{n}-abcde!"
        unrelated = RUN_ROOT / f"pr-followup-{other_n}-b2c3d4"
        malformed.mkdir()
        unrelated.mkdir()
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "1")
            assert symlink.is_symlink()
            assert malformed.exists()
            assert unrelated.exists()
        finally:
            symlink.unlink(missing_ok=True)
            shutil.rmtree(malformed, ignore_errors=True)
            shutil.rmtree(unrelated, ignore_errors=True)


class TestRootReviewerDiffRetention:
    def test_unscoped_sweep_reports_owned_root_diff_without_deleting(self, tmp_path):
        repo = _build_repo(tmp_path)
        n = _unique_n()
        diff_file = TMP / f"pr-{n}-review.diff"
        diff_file.write_text("diff --git a/a b/a\n")
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", retained_artifacts="1")
            assert diff_file.exists()
        finally:
            diff_file.unlink(missing_ok=True)

    def test_scoped_sweep_reports_owned_root_diff_without_deleting(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        diff_file = TMP / f"pr-{n}-review.diff"
        diff_file.write_text("diff --git a/a b/a\n")
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", retained_artifacts="1")
            assert diff_file.exists()
            assert json.loads(result.stdout)["data"]["retained_artifacts"] == [
                {
                    "path": str(diff_file.resolve()),
                    "reason": "root reviewer diff is not attributable to the scoped repository",
                }
            ]
        finally:
            diff_file.unlink(missing_ok=True)

    def test_scoped_sweep_ignores_unsafe_or_unrelated_root_diff_candidates(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        other_n = _unique_n()
        target = tmp_path / "target.diff"
        target.write_text("x")
        symlink = TMP / f"pr-{n}-linked.diff"
        symlink.symlink_to(target)
        directory = TMP / f"pr-{n}-directory.diff"
        directory.mkdir()
        empty_suffix = TMP / f"pr-{n}-.diff"
        empty_suffix.write_text("x")
        unrelated = TMP / f"pr-{other_n}-review.diff"
        unrelated.write_text("x")
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "1")
            assert symlink.is_symlink()
            assert directory.is_dir()
            assert empty_suffix.exists()
            assert unrelated.exists()
        finally:
            symlink.unlink(missing_ok=True)
            directory.rmdir()
            empty_suffix.unlink(missing_ok=True)
            unrelated.unlink(missing_ok=True)


class TestRepoScopedFallbackWorktreeSweep:
    def test_legacy_fallback_worktree_attributed_by_origin(self, tmp_path):
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        foreign_base = tmp_path / "foreign"
        foreign_base.mkdir()
        foreign_repo = _build_scoped_repo(foreign_base, "https://github.com/other/repo.git")
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        own = PR_REVIEW_DIR / n
        theirs = PR_REVIEW_DIR / f"{n}-followup"
        _run("git", "worktree", "add", "--detach", str(own), "main", cwd=repo)
        _run("git", "worktree", "add", "--detach", str(theirs), "main", cwd=foreign_repo)
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "1", "0", "0", retained_wt="1")
            assert not own.exists()
            assert theirs.exists(), "foreign-origin legacy fallback worktree must be retained"
        finally:
            _cleanup_worktree(repo, own, None)
            _cleanup_worktree(foreign_repo, theirs, None)


# ── Review fixes: exact-tag run-dir matching, sibling pairing, invalid --repo ──


class TestRunDirExactTagMatching:
    def test_slug_suffix_collision_not_swept(self, tmp_path):
        """A foreign slug ENDING with our slug (our own resolves to
        "4-acme-app" for acme/app) plus the same PR number must not match —
        the exact-tag anchor forbids the `*` from absorbing a longer slug."""
        repo = _build_scoped_repo(tmp_path, "https://github.com/acme/app.git")
        n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        own = RUN_ROOT / f"pr-review-4-acme-app-{n}-a1b2c3"
        foreign = RUN_ROOT / f"pr-review-x-4-acme-app-{n}-b2c3d4"
        for d in (own, foreign):
            d.mkdir()
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", swept_rd="1")
            assert not own.exists()
            assert foreign.exists(), "suffix-colliding foreign slug must not be swept"
        finally:
            shutil.rmtree(own, ignore_errors=True)
            shutil.rmtree(foreign, ignore_errors=True)

    def test_unscoped_mode_never_matches_slugged_dirs(self, tmp_path):
        """Unscoped mode (no origin) must sweep ONLY legacy exact shapes — a
        slugged dir (any repo's) is not a legacy name."""
        repo = _build_repo(tmp_path)  # no remote -> unscoped
        n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        legacy = RUN_ROOT / f"pr-review-{n}-c3d4e5"
        slugged = RUN_ROOT / f"pr-review-7-octocat-widgets-{n}-d4e5f6"
        for d in (legacy, slugged):
            d.mkdir()
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", swept_rd="1")
            assert not legacy.exists()
            assert slugged.exists(), "unscoped sweep must not touch slugged dirs"
        finally:
            shutil.rmtree(legacy, ignore_errors=True)
            shutil.rmtree(slugged, ignore_errors=True)


class TestThreadsSiblingDirectory:
    def test_legacy_threads_paired_with_addr_feedback_sibling(self, tmp_path):
        """$N-threads.json is an address-feedback artifact: its set-pair sibling
        is $ADDR_FEEDBACK_DIR/$N.json (same directory), never the pr-review
        flow's $N.json. Foreign sibling in the SAME directory -> retained."""
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        ADDR_FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
        threads = ADDR_FEEDBACK_DIR / f"{n}-threads.json"
        foreign_sibling = ADDR_FEEDBACK_DIR / f"{n}.json"
        threads.write_text("[]")
        foreign_sibling.write_text(json.dumps({"url": f"https://github.com/other/repo/pull/{n}"}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", retained_sf="2")
            assert threads.exists(), "threads paired with a foreign same-directory sibling must be retained"
            assert foreign_sibling.exists()
        finally:
            threads.unlink(missing_ok=True)
            foreign_sibling.unlink(missing_ok=True)


class TestSiblingNoHeadShaRetains:
    def test_sibling_fingerprint_without_head_sha_retains_pair(self, tmp_path):
        """oid-without---head-sha: the pair (sibling + threads) must both be
        retained — never sibling-retained-threads-swept divergence."""
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        ADDR_FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
        threads = ADDR_FEEDBACK_DIR / f"{n}-threads.json"
        sibling = ADDR_FEEDBACK_DIR / f"{n}.json"
        threads.write_text("[]")
        sibling.write_text(json.dumps({"headRefOid": "a" * 40}))
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))  # no --head-sha
            _assert_contract(result, "0", "0", "0", retained_sf="2")
            assert threads.exists() and sibling.exists()
            payload = json.loads(result.stdout)
            reasons = " | ".join(r["reason"] for r in payload["data"]["retained_state_files"])
            assert "no --head-sha" in reasons
        finally:
            threads.unlink(missing_ok=True)
            sibling.unlink(missing_ok=True)


class TestRunDirConvergeTag:
    def test_converge_shaped_run_dir_swept_when_pr_keyed(self, tmp_path):
        """review-converge-<slug>-<N>-<rand> is a sanctioned producer shape and
        must stay sweepable when its LOOP_ID was a PR number."""
        repo = _build_scoped_repo(tmp_path)
        n = _unique_n()
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        d = RUN_ROOT / f"review-converge-7-octocat-widgets-{n}-a1b2c3"
        d.mkdir()
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path))
            _assert_contract(result, "0", "0", "0", swept_rd="1")
            assert not d.exists()
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestInvalidRepoFailsClosed:
    def test_invalid_repo_retains_legacy_state_and_skips_run_dirs(self, tmp_path):
        """A typo'd explicit --repo must not degrade to an unconditional legacy
        sweep: legacy state files are retained with a reason, run dirs are not
        globbed, and the envelope reports partial."""
        repo = _build_repo(tmp_path)  # no origin: scope comes only from the flag
        n = _unique_n()
        PR_REVIEW_DIR.mkdir(parents=True, exist_ok=True)
        RUN_ROOT.mkdir(parents=True, exist_ok=True)
        f = PR_REVIEW_DIR / f"{n}.json"
        f.write_text("{}")
        run_dir = RUN_ROOT / f"pr-review-{n}-e5f6a7"
        run_dir.mkdir()
        diff_file = TMP / f"pr-{n}-review.diff"
        diff_file.write_text("diff --git a/a b/a\n")
        try:
            result = _run_script(repo, n, _scoped_env(tmp_path), "--repo", "bogus")
            assert result.returncode == 0
            _assert_contract(
                result,
                "0",
                "0",
                "0",
                retained_sf="1",
                retained_artifacts="2",
                warnings=[INVALID_REPO_WARNING],
            )
            assert json.loads(result.stdout)["warnings"] == [INVALID_REPO_WARNING]
            assert f.exists(), "invalid --repo must retain legacy state files"
            assert run_dir.exists(), "invalid --repo must not glob run dirs"
            assert diff_file.exists(), "invalid --repo must retain root reviewer diffs"
            payload = json.loads(result.stdout)
            assert "invalid --repo" in payload["data"]["retained_state_files"][0]["reason"]
            assert {item["path"] for item in payload["data"]["retained_artifacts"]} == {
                str(run_dir.resolve()),
                str(diff_file.resolve()),
            }
        finally:
            f.unlink(missing_ok=True)
            shutil.rmtree(run_dir, ignore_errors=True)
            diff_file.unlink(missing_ok=True)


def test_invalid_repo_without_artifacts_reports_partial_envelope(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_tmp = tmp_path / "private-tmp"
    env = _scoped_env(tmp_path)

    result = _run_impl(
        private_tmp,
        _make_state_reaper(private_tmp),
        _make_session_reaper(private_tmp),
        repo,
        n,
        env,
        "--repo",
        "bogus",
    )

    _assert_contract(result, "0", "0", "0", warnings=[INVALID_REPO_WARNING])


def test_uncreated_private_state_roots_do_not_make_the_sweep_partial(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_tmp = tmp_path / "private-tmp"
    env = _scoped_env(tmp_path)

    result = _run_impl(
        private_tmp,
        _make_state_reaper(private_tmp),
        _make_session_reaper(private_tmp),
        repo,
        n,
        env,
    )

    _assert_contract(result, "0", "0", "1")
    assert not (private_tmp / "swe-workbench-pr-review").exists()
    assert not (private_tmp / "swe-workbench-address-feedback").exists()


@pytest.mark.parametrize("root_name", ["swe-workbench-pr-review", "swe-workbench-address-feedback"])
def test_impl_rejects_symlinked_state_roots_without_following_them(tmp_path, root_name):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_tmp = tmp_path / "private-tmp"
    private_tmp.mkdir()
    foreign_root = tmp_path / "foreign-state"
    foreign_root.mkdir()
    foreign_file = foreign_root / f"{n}.json"
    foreign_file.write_text("{}")
    state_root = private_tmp / root_name
    state_root.symlink_to(foreign_root, target_is_directory=True)
    env = _scoped_env(tmp_path)

    result = _run_impl(
        private_tmp,
        _make_state_reaper(private_tmp),
        _make_session_reaper(private_tmp),
        repo,
        n,
        env,
    )

    _assert_contract(result, "0", "0", "0", retained_sf="1")
    assert foreign_file.exists(), "a symlinked state root must never be traversed"
    assert json.loads(result.stdout)["data"]["retained_state_files"] == [
        {"path": str(state_root), "reason": "state root is a symlink"}
    ]


@pytest.mark.skipif(os.geteuid() != 0, reason="requires root to create a foreign-owned root")
def test_impl_rejects_foreign_owned_state_root(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    private_tmp = tmp_path / "private-tmp"
    private_tmp.mkdir()
    state_root = private_tmp / "swe-workbench-pr-review"
    state_root.mkdir()
    foreign_file = state_root / f"{n}.json"
    foreign_file.write_text("{}")
    account = pwd.getpwnam("nobody")
    env = _scoped_env(tmp_path)
    state_reaper = _make_state_reaper(private_tmp)
    session_reaper = _make_session_reaper(private_tmp)

    for path in (tmp_path, private_tmp, repo, tmp_path / "fake_home", state_reaper, session_reaper):
        path.chmod(0o755)

    def drop_privileges() -> None:
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)

    result = _run_impl(
        private_tmp,
        state_reaper,
        session_reaper,
        repo,
        n,
        env,
        preexec_fn=drop_privileges,
    )

    _assert_contract(result, "0", "0", "0", retained_sf="1")
    assert foreign_file.exists(), "a foreign-owned state root must not be enumerated"
    assert json.loads(result.stdout)["data"]["retained_state_files"] == [
        {"path": str(state_root), "reason": "state root is not owned by current user"}
    ]


def test_protected_leased_worktree_is_retained_while_safe_residual_is_removed(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    protected = tmp_path / "protected" / f"pr-review-{n}"
    safe = tmp_path / "safe" / f"pr-followup-{n}"
    protected.parent.mkdir()
    safe.parent.mkdir()
    _run("git", "worktree", "add", "-b", f"pr-review-{n}", str(protected), cwd=repo)
    _run("git", "worktree", "add", "-b", f"pr-followup-{n}", str(safe), cwd=repo)

    try:
        result = _run_script(
            repo,
            n,
            _scoped_env(tmp_path),
            "--protect-worktree",
            str(protected.resolve()),
        )

        _assert_contract(result, "1", "0", "0", retained_wt="1")
        payload = json.loads(result.stdout)
        assert protected.exists()
        assert not safe.exists()
        assert payload["data"]["retained_worktrees"] == [
            {"path": str(protected.resolve()), "reason": "active handoff lease protects this worktree"}
        ]
    finally:
        _cleanup_worktree(repo, protected, f"pr-review-{n}")
        _cleanup_worktree(repo, safe, f"pr-followup-{n}")


def test_live_lease_acquired_after_protection_snapshot_retains_residual_worktree(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    residual = tmp_path / "residual" / f"pr-review-{n}"
    residual.parent.mkdir()
    _run("git", "worktree", "add", "-b", f"pr-review-{n}", str(residual), cwd=repo)
    handoff_root = tmp_path / "handoff-state"
    repo_key, worktree_key = handoff_state.worktree_identity(residual)
    workspace = handoff_state.StatePaths(handoff_root).workspace_directory(repo_key, worktree_key)
    handoff_state.ensure_owner_directory(workspace)
    handoff_state.write_atomic(
        workspace / "lease.json",
        json.dumps({"schema_version": 1, "owner_harness": "claude", "epoch": 1, "checkpoint_id": "id", "receiver_session_ref": "foreign"}),
    )

    try:
        result = _run_script(repo, n, {**_scoped_env(tmp_path), "SWE_WORKBENCH_HANDOFF_STATE_DIR": str(handoff_root)})

        _assert_contract(result, "0", "0", "0", retained_wt="1")
        assert residual.exists()
        assert json.loads(result.stdout)["data"]["retained_worktrees"] == [
            {"path": str(residual.resolve()), "reason": "active handoff lease protects this worktree"}
        ]
    finally:
        _cleanup_worktree(repo, residual, f"pr-review-{n}")


def test_malformed_or_unreadable_protection_evidence_fails_closed(tmp_path):
    repo = _build_repo(tmp_path)
    n = _unique_n()
    residual = tmp_path / "residual" / f"pr-review-{n}"
    residual.parent.mkdir()
    _run("git", "worktree", "add", "-b", f"pr-review-{n}", str(residual), cwd=repo)

    try:
        result = _run_script(repo, n, _scoped_env(tmp_path), "--protect-worktree", "relative-path")

        _assert_contract(result, "0", "0", "0", retained_wt="1")
        retained = json.loads(result.stdout)["data"]["retained_worktrees"]
        assert residual.exists()
        assert retained == [{"path": str(residual.resolve()), "reason": "lease protection evidence unavailable"}]
    finally:
        _cleanup_worktree(repo, residual, f"pr-review-{n}")
