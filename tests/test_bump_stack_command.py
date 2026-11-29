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
    assert fm["argument-hint"].strip('"') == "<component [version], ...> [--grill | --standard]"
    assert 'description: "' in text
    assert 'argument-hint: "' in text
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
    assert "leaves a target whose first token is not a version" in text


def test_bump_stack_read_only_boundary_forbids_all_preapproval_mutation():
    text = BUMP_STACK_CMD.read_text(encoding="utf-8")
    read_only = text.split("## Read-only planning", 1)[1].split(
        "## Whole-plan approval", 1
    )[0]
    for prohibited_action in (
        "creating a worktree",
        "installing dependencies",
        "writing caches",
        "regenerating lockfiles",
        "editing files",
    ):
        assert prohibited_action in read_only


def test_bump_stack_orders_read_only_planning_before_mutation():
    text = BUMP_STACK_CMD.read_text(encoding="utf-8")
    planning = text.index("## Read-only planning")
    approval = text.index("## Whole-plan approval")
    execution = text.index("## Approved execution")
    assert planning < approval < execution
    assert text.index("swe-workbench:workflow-development") > approval


def test_dependency_upgrade_skill_is_earned_orchestrator():
    text = DEPENDENCY_SKILL.read_text(encoding="utf-8")
    fm = validate.parse_frontmatter(DEPENDENCY_SKILL, text=text)
    assert fm is not None and fm.get("orchestrator") == "true"
    assert len(text.splitlines()) <= 300


def test_stack_planning_stages_are_ordered():
    text = DEPENDENCY_SKILL.read_text(encoding="utf-8")
    inventory = text.index("### Stack Stage 1 — Read-only inventory and targets")
    evidence = text.index("### Stack Stage 2 — Evidence and global DAG")
    approval = text.index("### Stack Stage 3 — Whole-plan approval")
    execution = text.index("### Stack Stage 4 — Approved hop execution")
    assert inventory < evidence < approval < execution


def test_stack_mode_pins_high_risk_invariants():
    text = DEPENDENCY_SKILL.read_text(encoding="utf-8")
    for phrase in (
        "commands proven not to write caches",
        "module-qualified target overrides",
        "stable/LTS",
        "official release notes or migration guides",
        "unknown compatibility edge blocks approval",
        "composite hop",
        "green baseline",
        "full detected build, test, typecheck, and lint suite",
        "revertible commit range",
        "pin the last-good versions and file an issue",
    ):
        assert phrase in text


def test_stack_hop_safety_rules_are_ordered():
    text = DEPENDENCY_SKILL.read_text(encoding="utf-8")
    stage = text.split("### Stack Stage 4 — Approved hop execution", 1)[1]
    baseline = stage.index("Establish a green baseline")
    execute = stage.index("Execute frozen DAG-ready hops sequentially")
    verify = stage.index("After every hop")
    recovery = stage.index("A red hop stops the run")
    assert baseline < execute < verify < recovery


def test_stack_mode_names_supported_repository_markers():
    text = DEPENDENCY_SKILL.read_text(encoding="utf-8")
    for marker in (
        "package.json",
        "pom.xml",
        "build.gradle",
        "pyproject.toml",
        "Cargo.toml",
        "go.work",
    ):
        assert marker in text


def test_workflow_grill_lists_bump_stack():
    text = GRILL_SKILL.read_text(encoding="utf-8")
    assert "/swe-workbench:bump-stack" in text
    assert "eight interactive commands" in text


def test_pi_plan_mode_docs_list_bump_stack():
    assert "`bump-stack`" in PI_PLAN_MODE.read_text(encoding="utf-8")


def test_bump_stack_is_in_public_command_docs():
    catalog = DOCS_CATALOG.read_text(encoding="utf-8")
    readme = README.read_text(encoding="utf-8")
    assert "| `/swe-workbench:bump-stack" in catalog
    commands_line = next(
        line for line in readme.splitlines() if line.strip().startswith("- **Commands**")
    )
    assert "/swe-workbench:bump-stack" in commands_line


def test_workflow_catalogs_describe_coordinated_stack_mode():
    for path in (DOCS_CATALOG, AGENT_WORKFLOWS):
        text = path.read_text(encoding="utf-8")
        assert "compatibility DAG" in text
        assert "/swe-workbench:bump-stack" in text
