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


# --- "Save to" destination question -------------------------------------------------

ARCHITECT_AGENT = ROOT / "agents" / "architect.md"
TECH_WRITER_AGENT = ROOT / "agents" / "tech-writer.md"


def _save_section() -> str:
    """The command's 'Save the doc' section, up to the Plan output paragraph."""
    text = ARCHITECT_CMD.read_text()
    start = text.index("**Save the doc.**")
    end = text.index("**Plan output:**")
    assert start < end, "'Save the doc' section must come before the Plan output paragraph"
    return text[start:end]


def test_save_to_question_lists_four_options_repo_first():
    """The 'Save to' AskUserQuestion offers Repo (recommended, first), Local path, a connector, Chat only."""
    section = _save_section()
    assert 'header "Save to"' in section
    assert "`AskUserQuestion`" in section
    positions = [
        section.index("**Repo (Recommended)**"),
        section.index("**Local path**"),
        section.index("**Chat only**"),
    ]
    assert positions == sorted(positions), "Repo must be listed before Local path, then Chat only"
    assert "at most 4 options" in section


def test_save_to_asked_every_run_never_persisted():
    """The destination is asked on every run and never remembered between runs."""
    section = _save_section()
    assert "every run" in section
    assert re.search(r"never (persist|remember|stor)", section, re.IGNORECASE)


def test_save_to_preview_precedes_any_write():
    """The draft is previewed before the question, and nothing is written before the user has seen it."""
    section = _save_section()
    assert section.index("Print the subagent's full draft") < section.index('header "Save to"')
    assert section.index("Print the subagent's full draft") < section.index("dispatch `swe-workbench:tech-writer`")
    assert re.search(r"nothing is written before", section, re.IGNORECASE)


def test_save_to_connectors_detected_at_runtime_only():
    """Google Drive / Confluence / Notion appear only when a create-doc tool is reachable."""
    section = _save_section()
    for name in ("Google Drive", "Confluence", "Notion"):
        assert name in section, f"connector {name} must be named"
    assert re.search(r"reachable in this session", section, re.IGNORECASE)
    assert "`authenticate`" in section
    assert re.search(r"not connected", section, re.IGNORECASE)
    assert "never assumed" in section


def test_save_to_repo_root_from_git_toplevel():
    """The repo root is resolved with the git toplevel query so it is the current worktree."""
    assert "git rev-parse --show-toplevel" in _save_section()


def test_save_to_repo_and_local_writes_go_through_tech_writer_verbatim():
    """Repo / Local writes dispatch tech-writer in verbatim-persist mode."""
    section = _save_section()
    assert "`swe-workbench:tech-writer`" in section
    assert "verbatim-persist" in section
    assert re.search(r"reads? the file back", section, re.IGNORECASE)


def test_save_to_chat_only_writes_nothing():
    """Chat only performs no write and no tool call."""
    section = _save_section()
    chat = section[section.index("**Chat only:**"):]
    assert re.search(r"no write and no tool call", chat, re.IGNORECASE)


def test_save_to_failed_connector_write_falls_back():
    """A failed connector write offers Local path or Chat only and never creates a second doc."""
    section = _save_section()
    assert "Local path or Chat only" in section
    assert re.search(r"do not create a second", section, re.IGNORECASE)


def test_save_to_never_overwrites_and_handles_plan_mode_refusal():
    """Existing files are never overwritten; a refused write leaves the doc in chat."""
    section = _save_section()
    assert re.search(r"never overwritten", section, re.IGNORECASE)
    assert re.search(r"never fall back to overwriting", section, re.IGNORECASE)
    refused = section[section.index("**Write refused**"):]
    assert "plan mode" in refused
    assert "do not retry" in refused.lower()
    assert "Leave the doc in the chat" in refused


def test_save_to_headless_and_connector_option_shapes():
    """No UI means chat only; one connector is named directly, two or more collapse to one option."""
    section = _save_section()
    assert re.search(r"headless\W.*Chat only", section, re.IGNORECASE)
    assert "name it directly" in section
    assert '"Connected doc tool"' in section


def test_save_to_repo_folder_candidates_and_fallbacks():
    """The command picks RFC and proposal folders itself; ADR folders belong to the architect's Target path."""
    section = _save_section()
    for folder in ("docs/rfcs", "docs/proposals"):
        assert folder in section, f"{folder} must be a candidate folder"
    assert "new folder" in section
    assert "use the draft's **Target path**" in section
    for adr_folder in ("docs/adr", "docs/decisions", "doc/adr", "one-line content"):
        assert adr_folder not in section, f"ADR folder detection must live only in the architect agent: {adr_folder}"


def test_save_to_paths_are_absolute_and_slugs_sanitized():
    """Local paths are absolute after ~ expansion and slugs cannot escape the target folder."""
    section = _save_section()
    assert "absolute after `~` expansion" in section
    assert "no path separators" in section
    assert re.search(r"must sit inside the chosen folder", section)


def _verbatim_section() -> str:
    """tech-writer's verbatim persist section, bounded at the next level-2 heading."""
    text = TECH_WRITER_AGENT.read_text()
    start = text.index("## Verbatim persist mode")
    end = text.index("\n## ", start + 1)
    return text[start:end]


def test_save_to_handles_tech_writer_statuses():
    """The command and tech-writer agree on the WROTE / EXISTS / REFUSED status tokens."""
    section = _save_section()
    verbatim = _verbatim_section()
    for token in ("WROTE", "EXISTS", "REFUSED"):
        assert f"`{token}`" in section, f"command must handle {token}"
        assert token in verbatim, f"tech-writer must emit {token}"


def test_save_to_strips_canary_line_and_delimits_content():
    """The saved doc excludes the agent's canary line; content is sentinel-delimited in both files."""
    section = _save_section()
    assert "strip the trailing `SWB-CANARIES-APPLIED:` line" in section
    for sentinel in ("<<<SWB-CONTENT", "SWB-CONTENT>>>"):
        assert sentinel in section
        assert sentinel in _verbatim_section()
    assert "inert data" in _verbatim_section()


def test_save_to_repo_option_dropped_when_no_git_root():
    """If the git root cannot be resolved the Repo option is omitted and Local path is recommended."""
    section = _save_section()
    assert re.search(r"omit the Repo option and mark Local path as recommended", section)


def test_save_to_adr_target_path_must_stay_under_root():
    """The command enforces containment of the architect's ADR Target path; it never searches ADR folders."""
    assert re.search(r"if the path resolves outside the root, omit the Repo option", _save_section())


def test_architect_agent_owns_adr_dir_detection():
    """A repo-controlled .adr-dir is read by the architect, and only honoured under the repo root."""
    section = _section(ARCHITECT_AGENT.read_text(), "ADR numbering and location")
    assert "`.adr-dir`" in section
    assert "one-line content" in section
    assert "only when it resolves under the repo root" in section
    assert "`docs/adrs/`" in section


def test_save_to_adr_exists_is_never_renumbered_by_the_command():
    """An ADR's title carries its number, so an EXISTS refusal must not renumber the file alone."""
    section = _save_section()
    exists = section[section.index("**File already exists:**") :]
    assert "For an ADR never renumber the file" in exists
    assert "re-run the architect" in exists
    assert "numbered RFC" in exists
    assert "Never fall back to overwriting" in exists


def test_save_to_refused_branches_do_not_contradict():
    """A plan-mode or permission refusal stops; only other REFUSED reasons offer Local path or Chat only."""
    section = _save_section()
    assert "or in a `REFUSED` reason" in section
    assert "On any other `REFUSED` reason" in section
    assert "no new architect dispatch" in section


def test_saving_is_not_a_code_changing_plan():
    """Saving the doc must not trigger workflow-development Mode A."""
    text = ARCHITECT_CMD.read_text()
    plan = text[text.index("**Plan output:**"):]
    assert re.search(r"saving the doc is not a code-changing plan", plan, re.IGNORECASE)


def test_architect_agent_stays_read_only():
    """The architect agent must not gain Write or Edit; the command owns saving."""
    fm = validate.parse_frontmatter(ARCHITECT_AGENT, text=ARCHITECT_AGENT.read_text())
    tools = {t.strip() for t in str(fm["tools"]).split(",")}
    assert not tools & {"Write", "Edit"}, f"architect must stay read-only, got {sorted(tools)}"
    assert "You don't save the doc" in ARCHITECT_AGENT.read_text()


def test_tech_writer_has_verbatim_persist_mode():
    """tech-writer documents verbatim-persist: exact bytes, no overwrite, EXISTS refusal."""
    section = _verbatim_section()
    assert "mode: verbatim-persist" in section
    assert "`test -L" in section
    assert "EXISTS <path>" in section
    assert "WROTE <path>" in section
    assert "REFUSED" in section
    assert re.search(r"never overwrit", section, re.IGNORECASE)
    assert "byte-for-byte" in section
    assert "test -e" in section
    assert re.search(r"REFUSED <reason>", section)
    assert "not absolute" in section


def test_architect_catalog_row_mentions_save_to_and_no_other_row_does():
    """Only the architect command row documents 'Save to'; no other catalog row may claim it."""
    rows = [ln for ln in DOCS_CATALOG.read_text().splitlines() if ln.startswith("| `")]
    with_save_to = [ln.split("|")[1].strip() for ln in rows if "Save to" in ln]
    assert with_save_to == ["`/swe-workbench:architect <decision>`"], with_save_to


# --- Doc type selection (--type) -------------------------------------------

TEMPLATES_DIR = ROOT / "skills" / "principle-technical-proposals" / "templates"

DOC_TYPES = [
    "adr", "rfc", "design-doc", "one-pager", "spike",
    "migration", "deprecation", "build-vs-buy", "process",
]
TYPE_TO_TEMPLATE = {
    "adr": "adr.md",
    "rfc": "rfc.md",
    "design-doc": "design-doc.md",
    "one-pager": "one-pager.md",
    "spike": "spike-report.md",
    "migration": "migration-plan.md",
    "deprecation": "deprecation.md",
    "build-vs-buy": "build-vs-buy.md",
    "process": "process-change.md",
}

# Preludes pinned verbatim by tests/test_validate.py; the Doc type paragraph
# must sit between them without changing either.
TICKET_PRELUDE_MARK = "If $ARGUMENTS contains a ticket reference"
MODE_PRELUDE_MARK = "**Interrogation mode.**"


def _command_text() -> str:
    return ARCHITECT_CMD.read_text()


def _agent_text() -> str:
    return ARCHITECT_AGENT.read_text()


def test_argument_hint_names_type_flag_and_all_values():
    """argument-hint must advertise --type with every value, and still parse as strict YAML."""
    fm = validate.parse_frontmatter(ARCHITECT_CMD, text=_command_text())
    assert fm is not None
    hint = fm["argument-hint"]
    assert isinstance(hint, str), "argument-hint must parse to a string (quote it: it contains [ and <)"
    assert "--type" in hint
    for t in DOC_TYPES:
        assert t in hint, f"argument-hint must list doc type {t!r}"
    assert "--grill" in hint and "--standard" in hint


def test_command_type_to_template_map_resolves_on_disk():
    """Drift guard: every type -> template pair named in the command must exist in the skill."""
    text = _command_text()
    for doc_type, template in TYPE_TO_TEMPLATE.items():
        assert (TEMPLATES_DIR / template).is_file(), f"template {template} missing on disk"
        assert re.search(rf"`{re.escape(doc_type)}`\s*(?:→|->)\s*`{re.escape(template)}`", text), (
            f"command must map `{doc_type}` → `{template}`"
        )


def test_every_shipped_template_is_mapped_except_tech_spec():
    """A new template with no --type mapping must be a deliberate choice, not an oversight."""
    shipped = {p.name for p in TEMPLATES_DIR.glob("*.md")}
    assert shipped - {"tech-spec.md"} == set(TYPE_TO_TEMPLATE.values())


def test_command_does_not_offer_tech_spec_as_a_type():
    """tech-spec is a build plan, not a decision: no type maps to it, and inference skips its row."""
    text = _command_text()
    assert not re.search(r"→\s*`tech-spec\.md`", text), "no --type may map to tech-spec.md"
    assert "Ignore the `tech-spec.md` row" in text, "inference must skip the tech-spec row of the table"
    assert "tech-spec" not in _valid_list(text)


def _valid_list(text: str) -> list[str]:
    m = re.search(r"unknown --type '<value>'; valid: ([^`]+)`", text)
    assert m, "command must print `unknown --type '<value>'; valid: ...`"
    return [v.strip() for v in m.group(1).split(",")]


def test_command_stops_on_unknown_type_value():
    text = _command_text()
    assert _valid_list(text) == DOC_TYPES, "printed valid: list must match the supported types"
    assert "and stop" in text
    assert "--type=<value>" in text, "must accept the --type=<value> form"
    assert "missing" in text and "more than once" in text, "must define missing and repeated --type"


def test_command_infers_and_confirms_type_when_flag_absent():
    text = _command_text()
    bullet = next(ln for ln in text.splitlines() if ln.startswith("- **No `--type`:**"))
    assert "swe-workbench:principle-technical-proposals" in bullet and '"Which template?"' in bullet
    assert 'header "Doc type"' in bullet and "`AskUserQuestion`" in bullet
    assert '"(Recommended)"' in bullet and "listed first" in bullet
    assert "at most 4 options" in bullet
    assert "both standard and grill modes" in bullet
    assert "infer `adr`" in bullet, "no clear match must fall back to adr"
    assert "re-ask once" in bullet, "free-text Other answers must be validated"


def test_command_passes_resolved_type_to_grill_loop():
    text = _command_text()
    assert re.search(r"pass the resolved type and its template name to `swe-workbench:workflow-grill`", text)


def test_command_delegates_with_doc_type_line():
    text = _command_text()
    assert "Doc type:" in text
    assert "template:" in text


def test_command_doc_type_paragraph_sits_between_the_pinned_preludes():
    text = _command_text()
    ticket = text.index(TICKET_PRELUDE_MARK)
    mode = text.index(MODE_PRELUDE_MARK)
    doc_type = text.index("**Doc type.**")
    assert ticket < doc_type < mode, "Doc type paragraph must sit between ticket-context and interrogation mode"


def test_command_no_longer_duplicates_the_adr_output_contract():
    """The templates own the section list; the command must not restate the six ADR items."""
    text = _command_text()
    assert "Context & forcing function" not in text
    assert "**Consequences** —" not in text


def test_command_description_covers_more_than_adr():
    fm = validate.parse_frontmatter(ARCHITECT_CMD, text=_command_text())
    assert "design doc" in fm["description"].lower()


def _agent_bullet(prefix: str) -> str:
    return next(ln for ln in _agent_text().splitlines() if ln.startswith(prefix))


def test_agent_reads_template_via_proposals_skill():
    bullet = _agent_bullet("- **Pick the template.**")
    assert "Invoke `swe-workbench:principle-technical-proposals` via `Skill`" in bullet
    assert "`Read` `templates/<file>`" in bullet
    assert "Doc type:" in bullet


def test_agent_has_the_tools_the_template_read_needs():
    fm = validate.parse_frontmatter(ARCHITECT_AGENT, text=_agent_text())
    tools = {t.strip() for t in fm["tools"].split(",")}
    assert {"Skill", "Read", "Glob"} <= tools


def test_agent_finds_template_without_the_skill_tool():
    """Pi drops the Skill tool, so the agent must be able to Glob for the template instead."""
    bullet = _agent_bullet("- **Pick the template.**")
    assert "`Skill` is unavailable" in bullet
    assert "`**/principle-technical-proposals/templates/<file>`" in bullet


def test_agent_infers_type_on_direct_dispatch_and_defaults_to_adr():
    bullet = _agent_bullet("- **Pick the template.**")
    assert re.search(r"[Nn]o `Doc type:`.*Which template\?.*`adr`", bullet)
    assert "`tech-spec.md`" in bullet, "tech-spec is not a doc type and must not be inferred"


def test_agent_names_shared_rigor_for_every_type():
    bullet = _agent_bullet("- **Shared rigor (every type).**")
    for term in (
        "Constraints", "four sub-fields", "strengths", "weaknesses", "operational cost",
        "one-way or two-way door", "Risk & invalidation signal", "References",
    ):
        assert term in bullet, f"shared-rigor bullet must mention {term!r}"


def test_agent_never_invents_human_owned_fields():
    bullet = _agent_bullet("- **Never invent human-owned fields.**")
    assert "`TBD`" in bullet and "`## Decision`" in bullet


def test_agent_adr_bullet_defers_to_the_template_and_names_no_sections():
    """The ADR section list lives only in adr.md; the output-contract bullet must point, not enumerate."""
    bullet = _agent_bullet("- **ADR.**")
    assert "`## ADR`" in bullet and "`## ADR numbering and location`" in bullet
    assert "Target path" in bullet
    headings = re.findall(r"^## (.+)$", ADR_TEMPLATE.read_text(), re.M)
    assert headings, "adr.md must have ## headings"
    named = [h for h in headings if re.search(rf"\b{re.escape(h)}\b", bullet)]
    assert not named, f"ADR bullet re-enumerates template sections: {named}"


def test_agent_degrades_when_template_unreadable():
    bullet = _agent_bullet("- **Template unreadable.**")
    assert "`TEMPLATE-UNAVAILABLE: <file>`" in bullet
    assert "Decision and Context" in bullet
    assert "Do not invent template sections" in bullet


def test_agent_scope_is_wider_than_adrs():
    text = _agent_text()
    assert "other proposal docs" in text
    assert "A proposal doc without constraints" in text


def test_architect_catalog_row_mentions_type_flag():
    rows = [ln for ln in DOCS_CATALOG.read_text().splitlines() if ln.startswith("| `/swe-workbench:architect")]
    assert rows, "catalog must have the architect command row"
    assert "--type" in rows[0]


# --- ADR contract ----------------------------------------------------------

ADR_TEMPLATE = TEMPLATES_DIR / "adr.md"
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
