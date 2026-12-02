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
    """The repo folder search covers the known ADR/RFC folders, .adr-dir content, and the proposals fallback."""
    section = _save_section()
    for folder in ("docs/adr", "docs/adrs", "docs/decisions", "doc/adr", "docs/rfcs", "docs/proposals"):
        assert folder in section, f"{folder} must be a candidate folder"
    assert "`.adr-dir`" in section
    assert "one-line content" in section
    assert "new folder" in section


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


def test_save_to_adr_dir_must_resolve_under_root():
    """A repo-controlled .adr-dir cannot steer the save outside the worktree."""
    assert re.search(r"only when it resolves under the root", _save_section())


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
