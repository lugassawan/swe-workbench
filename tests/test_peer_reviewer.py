from pathlib import Path

import validate

from helpers import sentinel_block

AGENTS = Path(__file__).parent.parent / "agents"


def _frontmatter(name):
    return validate.parse_frontmatter(AGENTS / f"{name}.md")


def _text(name):
    return (AGENTS / f"{name}.md").read_text(encoding="utf-8")


def test_peer_matches_the_reviewer_setup():
    peer, reviewer = _frontmatter("peer-reviewer"), _frontmatter("reviewer")
    for key in ("effort", "tools"):
        assert peer[key] == reviewer[key]
    # The peer is the last automated gate, so it runs one tier above the reviewer.
    assert (peer["model"], reviewer["model"]) == ("opus", "sonnet")


def test_peer_preloads_the_same_skills():
    def skills(name):
        return _text(name).split("skills:\n", 1)[1].split("\n---", 1)[0]

    assert skills("peer-reviewer") == skills("reviewer")


def test_peer_starts_without_instructions_or_memory():
    frontmatter = _text("peer-reviewer").split("---\n", 2)[1].splitlines()
    assert "omitClaudeMd: true" in frontmatter
    assert not any(line.startswith("memory:") for line in frontmatter)


def test_both_reviewers_inline_one_contract():
    blocks = {name: sentinel_block(_text(name), "review-contract.md") for name in ("reviewer", "peer-reviewer")}
    assert blocks["reviewer"] and blocks["reviewer"] == blocks["peer-reviewer"]


def test_peer_states_its_isolation_rules():
    text = _text("peer-reviewer")
    for phrase in ("PR number", "claims to check", "implementation context"):
        assert phrase in text
