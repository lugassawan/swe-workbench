from pathlib import Path

ROOT = Path(__file__).parent.parent
FEEDBACK = ROOT / "skills" / "workflow-address-feedback"
DEVELOPMENT = ROOT / "skills" / "workflow-development"


def _read(path):
    return path.read_text(encoding="utf-8")


def test_triage_mode_defaults_to_human_and_is_not_a_command_flag():
    skill = _read(FEEDBACK / "SKILL.md")
    assert "TRIAGE_MODE=human|auto" in skill and "reference/auto-triage.md" in skill
    assert "TRIAGE_MODE" not in _read(ROOT / "commands" / "address-feedback.md")


def test_auto_triage_only_handles_your_own_review_findings():
    text = _read(FEEDBACK / "reference" / "auto-triage.md")
    assert "--own-findings-only" in text and "not-own" in text
    assert "always wait" in text
    assert text.index("full test suite") < text.index("push")


def test_loop_is_capped_and_checks_the_cap_before_fixing():
    text = _read(DEVELOPMENT / "reference" / "peer-review-loop.md")
    for phrase in ("REVIEWER_AGENT=peer-reviewer", "TRIAGE_MODE=auto", "three reviews", "Medium", "ledger"):
        assert phrase in text
    assert text.index("third review") < text.index("TRIAGE_MODE=auto")


def test_loop_runs_only_after_phase_five_created_the_pr():
    text = _read(DEVELOPMENT / "reference" / "peer-review-loop.md")
    assert "created the pull request" in text
    for flow in ("extend", "redesign", "hotfix", "converge", "address-feedback"):
        assert flow in text


def test_phase_five_and_its_callers_point_at_the_loop():
    for path in (DEVELOPMENT / "SKILL.md", DEVELOPMENT / "templates" / "plan-workflow-section.md",
                 ROOT / "commands" / "implement.md"):
        assert "peer-review-loop" in _read(path) or "peer review loop" in _read(path), path
    assert "peer review loop" in _read(ROOT / "skills" / "workflow-commit-and-pr" / "SKILL.md")


def test_unattended_fetch_is_filtered_from_the_first_call():
    skill = _read(FEEDBACK / "SKILL.md")
    assert "before Phase 1" in skill
    assert skill.index("--own-findings-only") < skill.index("swe-workbench-address-feedback-fetch --pr")
