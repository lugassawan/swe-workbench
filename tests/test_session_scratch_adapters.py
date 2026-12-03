from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV, _clean_environment, real_tool_path

BIN = Path(__file__).parent.parent / "bin"
CLAUDE_ADAPTER = BIN / "swe-workbench-session-scratch-adapter-claude"
PI_ADAPTER = BIN / "swe-workbench-session-scratch-adapter-pi"
CLAUDE_REAPER = BIN / "swe-workbench-reap-session-scratch"
CLAUDE_ROOT = Path(f"/tmp/claude-{os.getuid()}")
CLAUDE_SESSION_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
PROJECT = "pytest-session-scratch-adapter"
SECOND_PROJECT = "pytest-session-scratch-adapter-second"
LINE_BREAKING_PROJECT = "pytest-session-scratch-adapter\nline-break"
# `s/` holds live sessions' scratchpads: only ever remove the fake ids' children.
HASHED_ROOT = CLAUDE_ROOT / "s"
# Pinned independently of the adapter: sha256 of the lowercased id, first 8 bytes
# big-endian, mod 10^12, zero-padded to 12 digits.
HASHED_NAMES = {
    CLAUDE_SESSION_ID: "918245899885",  # high bit set
    CLAUDE_SESSION_ID.upper(): "918245899885",
    "00000000-0000-4000-8000-000000000041": "081770085379",  # zero padding
    "00000000-0000-4000-8000-000000000006": "038397873784",  # both
}


@dataclass(frozen=True)
class AdapterDescriptor:
    adapter_id: str
    root: Path
    candidates: tuple[Path, ...]


def run_adapter(
    adapter: Path, env_overrides: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(_CLEAN_ENV)
    env.update(env_overrides or {})
    return subprocess.run(
        [str(adapter)],
        capture_output=True,
        text=True,
        cwd=adapter.parent,
        env=env,
    )


def parse_descriptor(stdout: str) -> AdapterDescriptor:
    records = stdout.splitlines()
    assert records[0] == "SWB_SESSION_SCRATCH_V1"
    candidate_count = int(records[3])
    assert len(records) == candidate_count + 4
    return AdapterDescriptor(
        adapter_id=records[1],
        root=Path(records[2]),
        candidates=tuple(Path(record) for record in records[4:]),
    )


def make_claude_scratchpad(
    *, project: str = PROJECT, leaf: str = "scratchpad"
) -> Path:
    target = CLAUDE_ROOT / project / CLAUDE_SESSION_ID / leaf
    target.mkdir(parents=True)
    return target


def make_hashed_scratchpad(session_id: str = CLAUDE_SESSION_ID) -> Path:
    target = HASHED_ROOT / HASHED_NAMES[session_id] / "scratchpad"
    target.mkdir(parents=True)
    return target


def make_tool_path(directory: Path, *tools: str) -> str:
    """A PATH holding only the named tools, so hash tool lookup is controllable."""
    directory.mkdir()
    for tool in ("bash", "id", "tr", "grep", *tools):
        # Never wrap a version-manager shim: with this PATH it would call itself.
        real = real_tool_path(tool, required=False)
        if real is None:
            pytest.skip(f"{tool} is not installed")
        shim = directory / tool
        # A wrapper, not a symlink: macOS shasum locates its helper beside itself.
        shim.write_text(f'#!/bin/sh\nexec {shlex.quote(real)} "$@"\n')
        shim.chmod(0o755)
    return str(directory)


def remove_claude_scratchpads() -> None:
    for project in (PROJECT, SECOND_PROJECT, LINE_BREAKING_PROJECT):
        shutil.rmtree(CLAUDE_ROOT / project, ignore_errors=True)
    for name in set(HASHED_NAMES.values()):
        shutil.rmtree(HASHED_ROOT / name, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_claude_scratchpad_projects() -> None:
    remove_claude_scratchpads()
    yield
    remove_claude_scratchpads()


def test_claude_adapter_is_inactive_without_session_id() -> None:
    result = run_adapter(CLAUDE_ADAPTER)

    assert result.returncode == 3
    assert result.stdout == ""


def test_pi_adapter_is_inactive_without_session_id() -> None:
    result = run_adapter(PI_ADAPTER)

    assert result.returncode == 3
    assert result.stdout == ""


def test_pi_adapter_is_active_but_unsupported() -> None:
    result = run_adapter(PI_ADAPTER, {"PI_SESSION_ID": "0198f6b8-example"})

    assert result.returncode == 5
    assert result.stdout == ""
    assert "no sanctioned session scratch path" in result.stderr


@pytest.mark.parametrize("session_id", ["session\ridentifier", "session\nidentifier"])
def test_pi_adapter_rejects_line_breaking_session_id(session_id: str) -> None:
    result = run_adapter(PI_ADAPTER, {"PI_SESSION_ID": session_id})

    assert result.returncode == 4
    assert result.stdout == ""
    assert "PI_SESSION_ID contains control characters" in result.stderr


def test_pi_adapter_rejects_leading_control_byte_before_large_payload(
    tmp_path: Path,
) -> None:
    grep = tmp_path / "grep"
    grep.write_text("#!/usr/bin/env bash\nIFS= read -r -n 1 _\n")
    grep.chmod(0o755)
    session_id = "\x1f" + "payload" * 16_384

    result = run_adapter(
        PI_ADAPTER,
        {
            "PATH": f"{tmp_path}:{_CLEAN_ENV['PATH']}",
            "PI_SESSION_ID": session_id,
        },
    )

    assert result.returncode == 4
    assert result.stdout == ""
    assert "PI_SESSION_ID contains control characters" in result.stderr


def test_pi_session_file_cannot_authorize_scratch(tmp_path: Path) -> None:
    session_file = tmp_path / "session.jsonl"
    session_file.write_text("{}\n")
    scratch = tmp_path / "scratchpad"
    scratch.mkdir()
    (scratch / "keep.txt").write_text("x")

    result = run_adapter(
        PI_ADAPTER,
        {"PI_SESSION_ID": "0198f6b8-example", "PI_SESSION_FILE": str(session_file)},
    )

    assert result.returncode == 5
    assert result.stdout == ""
    assert (scratch / "keep.txt").exists()


def test_clean_environment_strips_native_session_markers() -> None:
    clean_environment = _clean_environment(
        {
            "CLAUDE_CODE_SESSION_ID": "claude-session",
            "PI_SESSION_ID": "pi-session",
            "PRESERVED": "value",
        }
    )

    assert clean_environment == {"PRESERVED": "value"}


@pytest.mark.parametrize(
    "session_id",
    ["not-a-session-id", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeee\nextra"],
)
def test_claude_adapter_rejects_malformed_session_id(session_id: str) -> None:
    result = run_adapter(CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": session_id})

    assert result.returncode == 4
    assert result.stdout == ""


def test_claude_adapter_rejects_zero_scratchpad_candidates() -> None:
    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 4
    assert result.stdout == ""


def test_claude_adapter_rejects_multiple_project_candidates() -> None:
    make_claude_scratchpad()
    make_claude_scratchpad(project=SECOND_PROJECT)

    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 4
    assert result.stdout == ""


def test_claude_adapter_rejects_line_breaking_relative_candidate() -> None:
    make_claude_scratchpad(project=LINE_BREAKING_PROJECT)

    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 4
    assert result.stdout == ""


def test_claude_adapter_rejects_differently_named_leaf() -> None:
    make_claude_scratchpad(leaf="not-scratchpad")

    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 4
    assert result.stdout == ""


def test_claude_adapter_emits_relative_native_candidate() -> None:
    target = make_claude_scratchpad()

    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        "SWB_SESSION_SCRATCH_V1",
        "claude",
        str(CLAUDE_ROOT),
        "1",
        f"{PROJECT}/{CLAUDE_SESSION_ID}/scratchpad",
    ]
    assert parse_descriptor(result.stdout) == AdapterDescriptor(
        adapter_id="claude",
        root=CLAUDE_ROOT,
        candidates=(Path(f"{PROJECT}/{CLAUDE_SESSION_ID}/scratchpad"),),
    )
    assert target.exists()


def test_reaper_clears_current_claude_scratchpad_contents() -> None:
    target = make_claude_scratchpad()
    (target / "leftover.txt").write_text("x")

    result = run_adapter(
        CLAUDE_REAPER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        "SWEPT_SESSION_FILES=1",
        "SESSION_SCRATCH_OUTCOME=resolved",
    ]
    assert target.is_dir()
    assert list(target.iterdir()) == []


@pytest.mark.parametrize(
    ("env_overrides", "outcome"),
    [
        ({}, "inactive"),
        ({"PI_SESSION_ID": "0198f6b8-example"}, "unsupported"),
        ({"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}, "unresolved"),
    ],
)
def test_reaper_reports_the_outcome_of_the_packaged_adapters(
    env_overrides: dict[str, str], outcome: str
) -> None:
    result = run_adapter(CLAUDE_REAPER, env_overrides)

    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        "SWEPT_SESSION_FILES=0",
        f"SESSION_SCRATCH_OUTCOME={outcome}",
    ]


@pytest.mark.parametrize("session_id", list(HASHED_NAMES))
def test_claude_adapter_derives_hashed_scratchpad(session_id: str) -> None:
    make_hashed_scratchpad(session_id)

    result = run_adapter(CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": session_id})

    assert result.returncode == 0, result.stderr
    assert parse_descriptor(result.stdout) == AdapterDescriptor(
        adapter_id="claude",
        root=CLAUDE_ROOT,
        candidates=(Path(f"s/{HASHED_NAMES[session_id]}/scratchpad"),),
    )


@pytest.mark.parametrize("own_exists", [False, True])
def test_claude_adapter_never_picks_another_sessions_hashed_scratchpad(
    own_exists: bool,
) -> None:
    make_hashed_scratchpad("00000000-0000-4000-8000-000000000041")
    if own_exists:
        make_hashed_scratchpad()

    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    if not own_exists:
        assert result.returncode == 4
        assert result.stdout == ""
        return
    assert result.returncode == 0, result.stderr
    assert parse_descriptor(result.stdout).candidates == (
        Path(f"s/{HASHED_NAMES[CLAUDE_SESSION_ID]}/scratchpad"),
    )


def test_claude_adapter_rejects_both_layouts_at_once() -> None:
    make_claude_scratchpad()
    make_hashed_scratchpad()

    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 4
    assert result.stdout == ""


def test_claude_adapter_counts_a_symlink_at_the_hashed_path(tmp_path: Path) -> None:
    make_claude_scratchpad()
    parent = HASHED_ROOT / HASHED_NAMES[CLAUDE_SESSION_ID]
    parent.mkdir(parents=True)
    (parent / "scratchpad").symlink_to(tmp_path / "nowhere")

    result = run_adapter(
        CLAUDE_ADAPTER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 4
    assert result.stdout == ""


@pytest.mark.parametrize("tool", ["sha256sum", "shasum"])
def test_claude_adapter_works_with_either_hash_tool(
    tool: str, tmp_path: Path
) -> None:
    make_hashed_scratchpad()

    result = run_adapter(
        CLAUDE_ADAPTER,
        {
            "CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID,
            "PATH": make_tool_path(tmp_path / "tools", tool),
        },
    )

    assert result.returncode == 0, result.stderr
    assert parse_descriptor(result.stdout).candidates == (
        Path(f"s/{HASHED_NAMES[CLAUDE_SESSION_ID]}/scratchpad"),
    )


def test_claude_adapter_without_a_hash_tool_resolves_nothing(tmp_path: Path) -> None:
    make_claude_scratchpad()

    result = run_adapter(
        CLAUDE_ADAPTER,
        {
            "CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID,
            "PATH": make_tool_path(tmp_path / "tools"),
        },
    )

    assert result.returncode == 4
    assert result.stdout == ""
    assert "no SHA-256 tool" in result.stderr


@pytest.mark.parametrize("output", ["", "not-a-digest  -", "abc123  -"])
def test_claude_adapter_rejects_a_malformed_digest(
    output: str, tmp_path: Path
) -> None:
    make_claude_scratchpad()
    path = make_tool_path(tmp_path / "tools")
    fake = tmp_path / "tools" / "sha256sum"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' {shlex.quote(output)}\n")
    fake.chmod(0o755)

    result = run_adapter(
        CLAUDE_ADAPTER,
        {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID, "PATH": path},
    )

    assert result.returncode == 4
    assert result.stdout == ""
    assert "unexpected digest" in result.stderr


def test_reaper_clears_current_hashed_claude_scratchpad_contents() -> None:
    target = make_hashed_scratchpad()
    (target / "leftover.txt").write_text("x")

    result = run_adapter(
        CLAUDE_REAPER, {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION_ID}
    )

    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        "SWEPT_SESSION_FILES=1",
        "SESSION_SCRATCH_OUTCOME=resolved",
    ]
    assert target.is_dir()
    assert list(target.iterdir()) == []
