"""Contract for /swe-workbench:roadmap: a goal becomes phased outcomes, written by the command."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
COMMAND = ROOT / "commands" / "roadmap.md"
AGENT = ROOT / "agents" / "product-manager.md"


def _command() -> str:
    return COMMAND.read_text(encoding="utf-8")


def _section(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin : text.index(end, begin)]


def test_argument_hint_declares_output_and_mode_flags():
    hint = next(l for l in _command().splitlines() if l.startswith("argument-hint:"))
    assert "[--output file|github]" in hint
    assert "[--grill | --standard]" in hint


def test_command_delegates_drafting_to_roadmap_mode():
    text = _command()
    assert "`swe-workbench:product-manager`" in text
    assert "Roadmap mode" in text


def test_output_is_asked_whenever_the_flag_is_missing():
    text = _command()
    assert "asked on every run" in text
    assert "**File**" in text and "**GitHub**" in text


def test_file_output_offers_local_or_drive_and_never_overwrites():
    text = _section(_command(), "## File output", "## GitHub output")
    assert "docs/roadmap/<slug>.md" in text
    assert "Google Drive" in text and "create a file" in text
    assert "never overwrite" in text.lower()
    assert "`swe-workbench:tech-writer`" in text and "verbatim-persist" in text


def test_file_output_redacts_only_inside_a_public_repo():
    text = _section(_command(), "## File output", "## GitHub output")
    assert "swe-workbench-redact" in text
    assert "outside any git repository" in text


@pytest.mark.parametrize(
    "needle",
    [
        "gh auth refresh -s project",
        "gh project create",
        "gh api repos/{owner}/{repo}/milestones",
        "gh issue create",
        "--milestone",
        "gh project item-add",
        "swe-workbench-redact",
        "gh label list",
        "gh issue list --search",
    ],
)
def test_github_output_commands(needle):
    assert needle in _section(_command(), "## GitHub output", "## Cleanup")


def test_github_output_orders_creation_and_resumes_from_a_ledger():
    text = _section(_command(), "## GitHub output", "## Cleanup")
    assert text.index("gh project create") < text.index("repos/{owner}/{repo}/milestones -f")
    assert text.index("repos/{owner}/{repo}/milestones -f") < text.index("gh issue create")
    assert "ledger" in text
    assert "ask before reusing" in text.lower()
    assert "No umbrella issue" in text


def test_nothing_is_written_before_confirm():
    text = _command()
    local = _section(text, "## File output", "## GitHub output")
    assert local.index("`confirm`") < local.index("**Write.**")
    remote = _section(text, "## GitHub output", "## Cleanup")
    assert remote.index("`confirm`") < remote.index("gh project create")


def test_issues_are_never_attached_to_the_project_by_title():
    creates = [l for l in _command().splitlines() if "gh issue create" in l]
    assert creates
    for line in creates:
        command = line.split("`gh issue create", 1)[1].split("`", 1)[0]
        assert "--project" not in command


def test_resume_reuses_the_saved_roadmap_instead_of_redrafting():
    text = _command()
    assert text.index("## Resume") < text.index("## Draft")
    assert ".roadmap.md" in text


def test_command_arms_pi_plan_mode_and_writes_only_after_approval():
    text = _command()
    assert text.split("---\n", 2)[2].lstrip().startswith("<!-- swb-phase: plan -->")
    approval = _section(text, "## Approval", "**Redaction.**")
    assert "submit_plan" in approval and "~/.pi/agent/plans/" in approval
    assert "no branch" in approval
    assert text.index("## Draft") < text.index("## Approval") < text.index("## File output")


def test_temp_files_use_a_sanctioned_cleanup_prefix():
    text = _command()
    assert "/tmp/capture-roadmap-" in text
    assert "swe-workbench-clean-state-files" in text


def test_product_manager_has_a_draft_only_roadmap_mode():
    text = AGENT.read_text(encoding="utf-8")
    mode = _section(text, "## Roadmap mode", "## Decision boundaries")
    for field in ("Outcome", "Value", "Acceptance criteria", "Work items", "Depends on", "Impact", "Effort"):
        assert field in mode
    assert "draft" in mode.lower() and "never" in mode.lower()
    assert "Does not manage a backlog, roadmap" not in text
    assert "One thought → one issue" in text
