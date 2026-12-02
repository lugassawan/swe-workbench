"""Tests for the /swe-workbench:document command (closes #176)."""

import re
from pathlib import Path

import validate

ROOT = Path(__file__).parent.parent
COMMANDS_DIR = ROOT / "commands"
DOCUMENT_CMD = COMMANDS_DIR / "document.md"
DOCS_CATALOG = ROOT / "docs" / "catalog.md"
README = ROOT / "README.md"


def test_document_command_file_exists():
    """commands/document.md must exist, have valid frontmatter, and reference `swe-workbench:tech-writer`."""
    assert DOCUMENT_CMD.exists(), "commands/document.md must exist"
    text = DOCUMENT_CMD.read_text()
    fm = validate.parse_frontmatter(DOCUMENT_CMD, text=text)
    assert fm is not None, "document.md must have valid frontmatter"
    assert "description" in fm, "document.md frontmatter must have a description field"
    assert "`swe-workbench:tech-writer`" in text, "document.md must reference the `swe-workbench:tech-writer` subagent"


def test_document_command_invokes_ticket_context():
    """commands/document.md must reference `swe-workbench:ticket-context`."""
    assert DOCUMENT_CMD.exists(), "commands/document.md must exist"
    text = DOCUMENT_CMD.read_text()
    assert "`swe-workbench:ticket-context`" in text, (
        "document.md must reference `swe-workbench:ticket-context` "
        "(ticket-context fetch is acceptance criterion #2)"
    )


def test_document_skill_referenced_in_command():
    """All swe-workbench: skill refs in document.md must resolve to skills/ or agents/ on disk."""
    skills_dir = ROOT / "skills"
    agents_dir = ROOT / "agents"
    text = DOCUMENT_CMD.read_text()
    pattern = re.compile(r"`swe-workbench:([\w-]+)`")
    missing = [
        sid for sid in set(pattern.findall(text))
        if not (skills_dir / sid).is_dir() and not (agents_dir / f"{sid}.md").is_file()
    ]
    assert not missing, f"document.md references non-existent skills or agents: {missing}"


def test_document_in_docs_catalog():
    """docs/catalog.md must have a row for /swe-workbench:document in the Commands table."""
    assert DOCS_CATALOG.exists(), "docs/catalog.md must exist"
    text = DOCS_CATALOG.read_text()
    assert "/swe-workbench:document" in text, (
        "docs/catalog.md must contain a row for /swe-workbench:document in the Commands table"
    )


def test_document_in_readme():
    """README.md Commands bullet must include /swe-workbench:document."""
    assert README.exists(), "README.md must exist"
    text = README.read_text()
    assert "/swe-workbench:document" in text, (
        "README.md must mention /swe-workbench:document"
    )
    lines = text.splitlines()
    commands_line = next(
        (ln for ln in lines if ln.strip().startswith("- **Commands**")),
        None,
    )
    assert commands_line is not None, (
        "README.md must have a '- **Commands**' bullet line"
    )
    assert "/swe-workbench:document" in commands_line, (
        "README.md '- **Commands**' bullet must include /swe-workbench:document"
    )


TECH_WRITER = ROOT / "agents" / "tech-writer.md"
ADR_WORD = re.compile(r"\bADRs?\b")


def _section(text: str, heading: str) -> str:
    """Body of the `## <heading>` section, up to the next `## ` heading."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"missing '## {heading}' section"
    return match.group(1)


def _catalog_row(marker: str) -> str:
    row = next((ln for ln in DOCS_CATALOG.read_text().splitlines() if marker in ln), None)
    assert row is not None, f"docs/catalog.md has no row containing {marker!r}"
    return row


def test_document_description_excludes_adr():
    """/document writes descriptive docs only; the description must not advertise ADRs."""
    fm = validate.parse_frontmatter(DOCUMENT_CMD, text=DOCUMENT_CMD.read_text())
    assert not ADR_WORD.search(fm["description"]), f"description still lists ADR: {fm['description']!r}"
    assert ": " not in fm["description"], "pi frontmatter contract forbids ': ' inside a description"


def test_document_artifact_type_list_excludes_adr():
    """The delegated artifact-type list must not offer ADR as a category."""
    text = DOCUMENT_CMD.read_text()
    line = next((ln for ln in text.splitlines() if ln.startswith("1. **Artifact type**")), None)
    assert line is not None, "document.md must keep its '1. **Artifact type**' output item"
    assert not ADR_WORD.search(line), f"artifact-type list still offers ADR: {line!r}"


def test_document_routes_decision_docs_to_architect():
    """A decision-doc request is redirected to /swe-workbench:architect, not delegated to tech-writer."""
    text = DOCUMENT_CMD.read_text()
    assert "/swe-workbench:architect" in text, "document.md must redirect decision docs to /swe-workbench:architect"
    lowered = text.lower()
    delegation = "delegate to the `swe-workbench:tech-writer`"
    assert delegation in lowered, f"document.md must keep the {delegation!r} step"
    ticket_fetch = "`swe-workbench:ticket-context`"
    redirect_at = text.index("/swe-workbench:architect")
    assert redirect_at < lowered.index(delegation), "the redirect must be stated before the tech-writer delegation"
    assert redirect_at < text.index(ticket_fetch), "the redirect must precede the ticket-context fetch"


def test_tech_writer_has_no_adr_artifact_type():
    """tech-writer must not own an ADR artifact type, its path convention, or the proposals fallback."""
    artifacts = _section(TECH_WRITER.read_text(), "Artifact types")
    assert not ADR_WORD.search(artifacts), "tech-writer Artifact types still names ADR"
    for needle in ("docs/adr/", "NNNN-", "principle-technical-proposals"):
        assert needle not in artifacts, f"tech-writer Artifact types still contains {needle!r}"


def test_tech_writer_output_and_preview_gate_exclude_adr():
    text = TECH_WRITER.read_text()
    for heading in ("Output contract", "Process"):
        assert not ADR_WORD.search(_section(text, heading)), f"tech-writer '{heading}' still mentions ADR"


def test_tech_writer_boundary_points_decision_docs_to_architect():
    boundary = _section(TECH_WRITER.read_text(), "Boundary")
    assert "/swe-workbench:architect" in boundary, "tech-writer Boundary must name /swe-workbench:architect"
    for doc in ("ADR", "RFC", "design doc"):
        assert doc in boundary, f"tech-writer Boundary must list {doc!r} as an architect-owned doc"


def test_catalog_document_row_mentions_adr_only_as_redirect():
    row = _catalog_row("`/swe-workbench:document")
    if ADR_WORD.search(row):
        assert "/swe-workbench:architect" in row, "catalog :document row names ADR without the architect redirect"
    assert "README, ADR" not in row, "catalog :document row still lists ADR as a documentable artifact"


def test_catalog_tech_writer_row_drops_adr():
    row = _catalog_row("| `swe-workbench:tech-writer`")
    assert not ADR_WORD.search(row), f"catalog tech-writer row still mentions ADR: {row!r}"
