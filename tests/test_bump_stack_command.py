"""Tests for the /swe-workbench:bump-stack command."""

from pathlib import Path

import validate

ROOT = Path(__file__).parent.parent
BUMP_STACK_CMD = ROOT / "commands" / "bump-stack.md"
DEPENDENCY_SKILL = ROOT / "skills" / "workflow-dependency-upgrade" / "SKILL.md"
GRILL_SKILL = ROOT / "skills" / "workflow-grill" / "SKILL.md"
PI_PLAN_MODE = ROOT / "docs" / "pi-plan-mode.md"
DOCS_CATALOG = ROOT / "docs" / "catalog.md"
README = ROOT / "README.md"
AGENT_WORKFLOWS = ROOT / "shared" / "agents" / "workflows.md"


def test_bump_stack_command_contract():
    text = BUMP_STACK_CMD.read_text(encoding="utf-8")
    fm = validate.parse_frontmatter(BUMP_STACK_CMD, text=text)
    assert fm is not None
    assert fm["argument-hint"] == "<component [version], ...> [--grill | --standard]"
    assert text.count("<!-- swb-phase: plan -->") == 1
    assert "`swe-workbench:workflow-dependency-upgrade`" in text


def test_bump_stack_defaults_to_grill_and_standard_is_explicit_escape():
    text = BUMP_STACK_CMD.read_text(encoding="utf-8")
    assert "no explicit mode signal" in text.lower()
    assert "MODE" in text and "grill" in text
    assert "--standard" in text
    assert "AskUserQuestion" not in text.split("## Read-only planning", 1)[0]


def test_bump_stack_target_selectors_are_unambiguous():
    text = BUMP_STACK_CMD.read_text(encoding="utf-8")
    assert "[module] component version" in text
    assert "module-qualified target overrides" in text


def test_bump_stack_orders_read_only_planning_before_mutation():
    text = BUMP_STACK_CMD.read_text(encoding="utf-8")
    planning = text.index("## Read-only planning")
    approval = text.index("## Whole-plan approval")
    execution = text.index("## Approved execution")
    assert planning < approval < execution
    assert text.index("swe-workbench:workflow-development") > approval
