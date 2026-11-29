"""Tests for bin/swe-workbench-new-run-dir."""

import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV

SCRIPT = Path(__file__).parent.parent / "bin" / "swe-workbench-new-run-dir"
REAPER = Path(__file__).parent.parent / "bin" / "swe-workbench-reap-run-dir"
REPO_ROOT = Path(__file__).parent.parent
PRODUCTION_RUN_ROOT = Path("/tmp/swe-workbench-run")


def run_entrypoint(*args: str, env=None, cwd=None):
    merged_env = dict(_CLEAN_ENV)
    if env is not None:
        merged_env.update(env)
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else str(REPO_ROOT),
        env=merged_env,
    )


def run_impl(tmp_base: Path, reaper: Path, *args: str, cwd=None, env=None):
    merged_env = dict(_CLEAN_ENV)
    if env is not None:
        merged_env.update(env)
    command = 'source "$1"; shift; swe_workbench_new_run_dir_impl "$@"'
    return subprocess.run(
        ["bash", "-c", command, "test-new-run-dir", str(SCRIPT), str(tmp_base), str(reaper), *args],
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else str(REPO_ROOT),
        env=merged_env,
    )


def make_private_reaper(tmp_base: Path) -> Path:
    reaper = tmp_base / "private-reaper"
    reaper.write_text(
        "#!/usr/bin/env bash\n"
        f"source {shlex.quote(str(REAPER))}\n"
        f"swe_workbench_reap_run_dir_impl {shlex.quote(str(tmp_base))} \"$@\"\n"
    )
    reaper.chmod(0o700)
    return reaper


def parse_run_dir(stdout: str) -> Path:
    path = stdout.strip()
    assert path, f"expected a bare path in stdout, got: {stdout!r}"
    return Path(path)


def make_backdated_dir(tmp_base: Path, name: str, age_hours: float) -> Path:
    directory = tmp_base / "swe-workbench-run" / name
    directory.mkdir(parents=True)
    backdated = time.time() - age_hours * 3600
    os.utime(directory, (backdated, backdated))
    return directory


def test_script_exists_and_is_executable():
    assert SCRIPT.exists(), f"missing {SCRIPT}"
    assert os.access(SCRIPT, os.X_OK), f"{SCRIPT} must be executable"


def test_impl_allocates_private_run_dir_with_mode_0700(tmp_path):
    result = run_impl(tmp_path, make_private_reaper(tmp_path), "pr-review", "42", cwd=tmp_path)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    run_dir = parse_run_dir(result.stdout)
    assert run_dir.parent == tmp_path / "swe-workbench-run"
    assert re.fullmatch(r"pr-review-42-[A-Za-z0-9]{6}", run_dir.name)
    assert run_dir.is_dir()
    assert run_dir.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize(
    "prefix",
    [
        "pr-review",
        "pr-followup",
        "address-feedback",
        "review-security",
        "review-contributor-trust",
        "extend",
        "capture",
        "audit-emit",
        "hotfix",
    ],
)
def test_impl_accepts_all_flow_prefixes(tmp_path, prefix):
    result = run_impl(tmp_path, make_private_reaper(tmp_path), prefix, "7", cwd=tmp_path)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert parse_run_dir(result.stdout).is_dir()


@pytest.mark.parametrize(
    "args",
    [
        ("not-a-flow", "1"),
        ("review-Security", "1"),
        ("pr-review", "abc"),
        ("pr-review",),
        (),
    ],
)
def test_impl_rejects_invalid_arguments(tmp_path, args):
    result = run_impl(tmp_path, make_private_reaper(tmp_path), *args)

    assert result.returncode != 0


def test_impl_creates_distinct_dirs_for_same_pr(tmp_path):
    reaper = make_private_reaper(tmp_path)
    first = run_impl(tmp_path, reaper, "pr-review", "42", cwd=tmp_path)
    second = run_impl(tmp_path, reaper, "pr-review", "42", cwd=tmp_path)

    assert first.returncode == second.returncode == 0
    first_dir = parse_run_dir(first.stdout)
    second_dir = parse_run_dir(second.stdout)
    assert first_dir != second_dir
    assert first_dir.is_dir() and second_dir.is_dir()


def test_impl_reaps_private_orphan_older_than_24h(tmp_path):
    stale = make_backdated_dir(tmp_path, "pr-review-99-old25h", 25)

    result = run_impl(tmp_path, make_private_reaper(tmp_path), "capture", "1", cwd=tmp_path)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not stale.exists()


def test_impl_keeps_private_orphan_younger_than_24h(tmp_path):
    young = make_backdated_dir(tmp_path, "pr-review-98-yng23h", 23)

    result = run_impl(tmp_path, make_private_reaper(tmp_path), "capture", "1", cwd=tmp_path)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert young.is_dir()


def test_impl_sweep_does_not_reach_sibling_state_dir(tmp_path):
    state_dir = tmp_path / "swe-workbench-pr-review"
    state_dir.mkdir()
    sentinel = state_dir / "999-triage.json"
    sentinel.write_text("{}")
    old_epoch = time.time() - 48 * 3600
    os.utime(sentinel, (old_epoch, old_epoch))

    result = run_impl(tmp_path, make_private_reaper(tmp_path), "capture", "1", cwd=tmp_path)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert sentinel.is_file()


def test_impl_embeds_explicit_repo_slug(tmp_path):
    result = run_impl(
        tmp_path,
        make_private_reaper(tmp_path),
        "pr-review",
        "42",
        "--repo",
        "octocat/widgets",
        cwd=tmp_path,
    )

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert re.fullmatch(
        r"pr-review-7-octocat-widgets-42-[A-Za-z0-9]{6}",
        parse_run_dir(result.stdout).name,
    )


def test_impl_uses_origin_slug_when_available(tmp_path):
    result = run_impl(tmp_path, make_private_reaper(tmp_path), "pr-review", "42")

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert re.fullmatch(
        r"pr-review-[a-zA-Z0-9._-]+-42-[A-Za-z0-9]{6}",
        parse_run_dir(result.stdout).name,
    )
    assert "-swe-workbench-" in parse_run_dir(result.stdout).name


def test_impl_uses_legacy_name_outside_git(tmp_path):
    plain_directory = tmp_path / "plain"
    plain_directory.mkdir()

    result = run_impl(
        tmp_path,
        make_private_reaper(tmp_path),
        "pr-review",
        "42",
        cwd=plain_directory,
    )

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert re.fullmatch(r"pr-review-42-[A-Za-z0-9]{6}", parse_run_dir(result.stdout).name)


@pytest.mark.parametrize(
    "args",
    [
        ("pr-review", "42", "--repo", "not-a-scope"),
        ("pr-review", "42", "--repo"),
        ("pr-review", "42", "bogus"),
        ("pr-review", "42", "--repo", "octocat/widgets", "--tmp-root", "/unsafe"),
    ],
)
def test_impl_rejects_invalid_repo_arguments(tmp_path, args):
    result = run_impl(tmp_path, make_private_reaper(tmp_path), *args)

    assert result.returncode == 1


def test_impl_reaps_slugged_private_orphan(tmp_path):
    stale = make_backdated_dir(tmp_path, "pr-review-octocat-widgets-42-zzzzzz", 25)

    result = run_impl(
        tmp_path,
        make_private_reaper(tmp_path),
        "pr-review",
        "43",
        "--repo",
        "octocat/widgets",
        cwd=tmp_path,
    )

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not stale.exists()


def test_impl_rejects_symlinked_scratch_root_without_touching_target(tmp_path):
    target = tmp_path / "user-files"
    target.mkdir()
    sentinel = target / "do-not-delete.txt"
    sentinel.write_text("user data")
    (tmp_path / "swe-workbench-run").symlink_to(target, target_is_directory=True)

    result = run_impl(tmp_path, make_private_reaper(tmp_path), "capture", "1", cwd=tmp_path)

    assert result.returncode == 1
    assert result.stdout == ""
    assert "symlink" in result.stderr
    assert list(target.iterdir()) == [sentinel]


def test_impl_rejects_non_directory_scratch_root(tmp_path):
    run_root = tmp_path / "swe-workbench-run"
    run_root.write_text("not a directory")

    result = run_impl(tmp_path, make_private_reaper(tmp_path), "capture", "1", cwd=tmp_path)

    assert result.returncode == 1
    assert result.stdout == ""
    assert "scratch root must be a directory" in result.stderr
    assert run_root.read_text() == "not a directory"


@pytest.mark.skipif(os.geteuid() != 0, reason="requires root to create a foreign-owned root")
def test_impl_rejects_foreign_owned_scratch_root_before_orphan_sweep(tmp_path):
    run_root = tmp_path / "swe-workbench-run"
    stale = make_backdated_dir(tmp_path, "pr-review-99-a1b2c3", 25)
    sentinel = stale / "do-not-delete.txt"
    sentinel.write_text("user data")
    os.chown(run_root, 1, 1)

    try:
        result = run_impl(tmp_path, make_private_reaper(tmp_path), "capture", "1", cwd=tmp_path)

        assert result.returncode == 1
        assert result.stdout == ""
        assert "foreign-owned" in result.stderr
        assert sentinel.exists()
    finally:
        os.chown(run_root, os.geteuid(), os.getegid())


def test_impl_stops_before_orphan_sweep_when_root_chmod_fails(tmp_path):
    stale = make_backdated_dir(tmp_path, "pr-review-99-a1b2c3", 25)
    sentinel = stale / "do-not-delete.txt"
    sentinel.write_text("user data")
    command_dir = tmp_path / "commands"
    command_dir.mkdir()
    chmod = command_dir / "chmod"
    chmod.write_text("#!/usr/bin/env bash\nexit 1\n")
    chmod.chmod(0o700)

    result = run_impl(
        tmp_path,
        make_private_reaper(tmp_path),
        "capture",
        "1",
        cwd=tmp_path,
        env={"PATH": f"{command_dir}{os.pathsep}{_CLEAN_ENV['PATH']}"},
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert "failed to secure scratch root" in result.stderr
    assert sentinel.exists()


def test_entrypoint_ignores_tmpdir_root_override(tmp_path):
    result = run_entrypoint("capture", "1", env={"TMPDIR": str(tmp_path)})

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    run_dir = parse_run_dir(result.stdout)
    try:
        assert run_dir.parent == PRODUCTION_RUN_ROOT.resolve()
        assert not (tmp_path / "swe-workbench-run").exists()
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def test_entrypoint_rejects_tmp_root_argument(tmp_path):
    result = run_entrypoint("capture", "1", "--tmp-root", str(tmp_path))

    assert result.returncode == 1
    assert not (tmp_path / "swe-workbench-run").exists()
