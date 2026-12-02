"""Tests for the /swe-workbench:architect command (closes #174)."""

import re
from pathlib import Path

import validate

ROOT = Path(__file__).parent.parent
COMMANDS_DIR = ROOT / "commands"
ARCHITECT_CMD = COMMANDS_DIR / "architect.md"
DOCS_CATALOG = ROOT / "docs" / "catalog.md"
README = ROOT / "README.md"


def test_architect_command_file_exists():
    """commands/architect.md must exist, have valid frontmatter, and reference `swe-workbench:architect`."""
    assert ARCHITECT_CMD.exists(), "commands/architect.md must exist"
    text = ARCHITECT_CMD.read_text()
    fm = validate.parse_frontmatter(ARCHITECT_CMD, text=text)
    assert fm is not None, "architect.md must have valid frontmatter"
    assert "description" in fm, "architect.md frontmatter must have a description field"
    # `name` is intentionally absent: commands are auto-discovered by filename; validate.py only requires `description`.
    assert "`swe-workbench:architect`" in text, "architect.md must reference the `swe-workbench:architect` subagent"


def test_architect_command_invokes_ticket_context():
    """commands/architect.md must reference `swe-workbench:ticket-context`."""
    assert ARCHITECT_CMD.exists(), "commands/architect.md must exist"
    text = ARCHITECT_CMD.read_text()
    assert "`swe-workbench:ticket-context`" in text, (
        "architect.md must reference `swe-workbench:ticket-context` "
        "(ticket-context fetch is acceptance criterion #2)"
    )


def test_architect_skill_referenced_in_command():
    """All swe-workbench: skill refs in architect.md must resolve to skills/ or agents/ on disk."""
    skills_dir = ROOT / "skills"
    agents_dir = ROOT / "agents"
    text = ARCHITECT_CMD.read_text()
    pattern = re.compile(r"`swe-workbench:([\w-]+)`")
    missing = [
        sid for sid in set(pattern.findall(text))
        if not (skills_dir / sid).is_dir() and not (agents_dir / f"{sid}.md").is_file()
    ]
    assert not missing, f"architect.md references non-existent skills or agents: {missing}"


def test_architect_in_docs_catalog():
    """docs/catalog.md must have a row for /swe-workbench:architect in the Commands table."""
    assert DOCS_CATALOG.exists(), "docs/catalog.md must exist"
    text = DOCS_CATALOG.read_text()
    assert "/swe-workbench:architect" in text, (
        "docs/catalog.md must contain a row for /swe-workbench:architect in the Commands table"
    )


def test_architect_in_readme():
    """README.md Commands bullet must include /swe-workbench:architect."""
    assert README.exists(), "README.md must exist"
    text = README.read_text()
    assert "/swe-workbench:architect" in text, (
        "README.md must mention /swe-workbench:architect"
    )
    lines = text.splitlines()
    commands_line = next(
        (ln for ln in lines if ln.strip().startswith("- **Commands**")),
        None,
    )
    assert commands_line is not None, (
        "README.md must have a '- **Commands**' bullet line"
    )
    assert "/swe-workbench:architect" in commands_line, (
        "README.md '- **Commands**' bullet must include /swe-workbench:architect"
    )


ARCHITECT_AGENT = ROOT / "agents" / "architect.md"
ADR_TEMPLATE = ROOT / "skills" / "principle-technical-proposals" / "templates" / "adr.md"
AGENTS_DIR = ROOT / "agents"


def _section(text: str, heading: str) -> str:
    """Body of the `## <heading>` section, up to the next `## ` heading."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"missing '## {heading}' section"
    return match.group(1)


def test_architect_agent_adr_section_uses_canonical_template():
    """The architect fills the principle-technical-proposals ADR template; it does not define its own shape."""
    adr = _section(ARCHITECT_AGENT.read_text(), "ADR")
    assert "swe-workbench:principle-technical-proposals" in adr
    assert "templates/adr.md" in adr
    template = ADR_TEMPLATE.read_text()
    for heading, pointer in (("## Context", "**Context**"), ("## Consequences", "**Consequences**")):
        assert heading in template and pointer in adr, f"architect must point at the template's {heading!r} section"
    assert "**Negative:**" in template and "Negative" in adr, "risk placement must match the template's Negative bullet"


def test_architect_agent_defines_adr_numbering_and_location():
    section = _section(ARCHITECT_AGENT.read_text(), "ADR numbering and location")
    for directory in ("docs/adr/", "docs/decisions/", "doc/adr/", "adr/"):
        assert directory in section, f"numbering rule must detect {directory}"
    assert "NNNN-<kebab-slug>.md" in section
    assert "Superseded by ADR-NNNN" in section, "numbering rule must require the superseded ADR's Status edit"


def test_architect_output_contract_leads_with_artifact_kind():
    contract = _section(ARCHITECT_AGENT.read_text(), "Output contract")
    assert contract.lstrip().startswith("- **Artifact kind**"), "Output contract must open with Artifact kind"
    assert "Target path" in contract, "ADR output must carry a proposed Target path"


def test_architect_command_points_at_template_instead_of_listing_adr_sections():
    text = ARCHITECT_CMD.read_text()
    assert "templates/adr.md" in text, "commands/architect.md must reference the ADR template by path"
    for enumerated in ("Context & forcing function", "Options considered", "Open questions"):
        assert enumerated not in text, f"commands/architect.md still re-enumerates {enumerated!r}"


def _single_shape_sources():
    return [*sorted(AGENTS_DIR.glob("*.md")), *sorted(COMMANDS_DIR.glob("*.md")), DOCS_CATALOG]


def test_adr_section_list_is_defined_only_by_the_template():
    """Single-shape ratchet: only templates/adr.md may enumerate ADR sections or Status values."""
    template = ADR_TEMPLATE.read_text()
    assert re.search(r"Proposed \| Accepted", template), "template must keep the Status vocabulary this ratchet guards"
    triad = re.compile(r"Context\s*/\s*Decision\s*/\s*Consequences")
    status_enum = re.compile(r"Status\s*\(Proposed|Proposed\s*\|\s*Accepted")
    offenders = [
        f"{path.relative_to(ROOT)}: {name}"
        for path in _single_shape_sources()
        for name, pattern in (("section triad", triad), ("status enumeration", status_enum))
        if pattern.search(path.read_text())
    ]
    assert not offenders, f"ADR shape defined outside templates/adr.md: {offenders}"


def test_adr_filename_rule_lives_only_in_architect_agent():
    """NNNN-<slug> ADR filename rules appear only in agents/architect.md."""
    rule = re.compile(r"NNNN-<")
    owners = {path.relative_to(ROOT).as_posix() for path in _single_shape_sources() if rule.search(path.read_text())}
    assert owners == {"agents/architect.md"}, f"ADR filename rule must live only in agents/architect.md, found {owners}"
