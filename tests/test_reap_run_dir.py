"""Tests for bin/swe-workbench-reap-run-dir."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV

SCRIPT = Path(__file__).parent.parent / "bin" / "swe-workbench-reap-run-dir"
REPO_ROOT = Path(__file__).parent.parent


def run_entrypoint(path: str, *args: str, env=None):
    merged_env = dict(_CLEAN_ENV)
    if env is not None:
        merged_env.update(env)
    return subprocess.run(
        ["bash", str(SCRIPT), path, *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=merged_env,
    )


def run_impl(tmp_base: Path, path: Path | str, *args: str):
    command = 'source "$1"; shift; swe_workbench_reap_run_dir_impl "$@"'
    return subprocess.run(
        [
            "bash",
            "-c",
            command,
            "test-reap-run-dir",
            str(SCRIPT),
            str(tmp_base),
            str(path),
            *args,
        ],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=_CLEAN_ENV,
    )


def make_run_dir(tmp_base: Path, name: str) -> Path:
    directory = tmp_base / "swe-workbench-run" / name
    directory.mkdir(parents=True)
    return directory


def test_script_exists_and_is_executable():
    assert SCRIPT.exists(), f"missing {SCRIPT}"
    assert os.access(SCRIPT, os.X_OK), f"{SCRIPT} must be executable"


def test_impl_removes_well_formed_private_run_dir(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42-a1b2c3")

    result = run_impl(tmp_path, directory)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not directory.exists()


@pytest.mark.parametrize(
    "prefix_and_id",
    [
        "pr-review-42",
        "pr-followup-999",
        "address-feedback-7",
        "review-security-15",
        "review-contributor-trust-15",
        "extend-3",
        "capture-1",
        "audit-emit-1",
        "hotfix-100",
    ],
)
def test_impl_accepts_all_name_shapes(tmp_path, prefix_and_id):
    directory = make_run_dir(tmp_path, f"{prefix_and_id}-a1b2c3")

    result = run_impl(tmp_path, directory)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not directory.exists()


def test_impl_treats_absent_private_path_as_idempotent(tmp_path):
    target = tmp_path / "swe-workbench-run" / "pr-review-999999-nonexi"

    result = run_impl(tmp_path, target)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"


def test_impl_refuses_private_root_itself(tmp_path):
    root = tmp_path / "swe-workbench-run"
    root.mkdir()

    result = run_impl(tmp_path, root)

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert root.is_dir()


def test_impl_refuses_two_levels_deep(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42-a1b2c3")
    nested = directory / "inner"
    nested.mkdir()

    result = run_impl(tmp_path, nested)

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert nested.is_dir()


def test_impl_refuses_dotdot_traversal(tmp_path):
    result = run_impl(tmp_path, f"{tmp_path}/swe-workbench-run/../../../etc")

    assert result.returncode != 0, f"stderr: {result.stderr!r}"


def test_impl_refuses_relative_path(tmp_path):
    result = run_impl(tmp_path, "pr-review-42-a1b2c3")

    assert result.returncode != 0, f"stderr: {result.stderr!r}"


def test_impl_refuses_empty_path(tmp_path):
    result = run_impl(tmp_path, "")

    assert result.returncode != 0, f"stderr: {result.stderr!r}"


def test_impl_refuses_symlink(tmp_path):
    root = tmp_path / "swe-workbench-run"
    root.mkdir()
    target = tmp_path / "symlink-target"
    target.mkdir()
    link = root / "pr-review-42-a1b2c3"
    link.symlink_to(target)

    result = run_impl(tmp_path, link)

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert link.is_symlink()
    assert target.is_dir()


def test_impl_refuses_bad_name_shape(tmp_path):
    directory = make_run_dir(tmp_path, "not-a-known-prefix-42-a1b2c3")

    result = run_impl(tmp_path, directory)

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert directory.is_dir()


def test_impl_refuses_name_missing_hash_suffix(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42")

    result = run_impl(tmp_path, directory)

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert directory.is_dir()


def test_impl_refuses_dir_containing_git(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42-a1b2c3")
    (directory / ".git").mkdir()

    result = run_impl(tmp_path, directory)

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert directory.is_dir()


def test_impl_refuses_non_directory(tmp_path):
    root = tmp_path / "swe-workbench-run"
    root.mkdir()
    target = root / "pr-review-42-a1b2c3"
    target.write_text("not a directory")

    result = run_impl(tmp_path, target)

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert target.is_file()


def test_impl_refuses_dir_owned_by_another_uid(tmp_path):
    if os.geteuid() != 0:
        pytest.skip("requires root to chown a directory to another UID")
    directory = make_run_dir(tmp_path, "pr-review-42-a1b2c3")
    try:
        os.chown(directory, 1, 1)
        result = run_impl(tmp_path, directory)
        assert result.returncode != 0, f"stderr: {result.stderr!r}"
        assert directory.is_dir()
    finally:
        os.chown(directory, os.getuid(), os.getgid())


def test_impl_reaps_one_dir_without_touching_sibling(tmp_path):
    first = make_run_dir(tmp_path, "pr-review-42-a1b2c3")
    second = make_run_dir(tmp_path, "pr-review-42-d4e5f6")

    result = run_impl(tmp_path, first)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not first.exists()
    assert second.is_dir()


def test_impl_accepts_slugged_basename(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-octocat-widgets-42-abc123")

    result = run_impl(tmp_path, directory)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not directory.exists()


def test_impl_accepts_slugged_review_mode_basename(tmp_path):
    directory = make_run_dir(tmp_path, "review-security-octocat-widgets-7-xyz789")

    result = run_impl(tmp_path, directory)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not directory.exists()


def test_impl_accepts_slugged_name_with_dots_and_underscores(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-octo.cat-wid_gets-9-q1w2e3")

    result = run_impl(tmp_path, directory)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not directory.exists()


def test_impl_rejects_slug_charset_violation(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-octocat;widgets-42-abc123")

    result = run_impl(tmp_path, directory)

    assert result.returncode == 1
    assert directory.is_dir()


def test_impl_accepts_legacy_basename(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42-abc123")

    result = run_impl(tmp_path, directory)

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert not directory.exists()


def test_entrypoint_refuses_private_root_when_tmpdir_is_overridden(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42-a1b2c3")

    result = run_entrypoint(str(directory), env={"TMPDIR": str(tmp_path)})

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert directory.is_dir()


def test_impl_refuses_tmp_root_argument(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42-a1b2c3")

    result = run_impl(tmp_path, directory, "--tmp-root", str(tmp_path))

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert directory.is_dir()


def test_entrypoint_refuses_tmp_root_argument(tmp_path):
    directory = make_run_dir(tmp_path, "pr-review-42-a1b2c3")

    result = run_entrypoint(str(directory), "--tmp-root", str(tmp_path))

    assert result.returncode != 0, f"stderr: {result.stderr!r}"
    assert directory.is_dir()
