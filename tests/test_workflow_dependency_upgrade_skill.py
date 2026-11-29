"""Structural tests for the Pi catalog-review guidance in the upgrade runbook."""

from pathlib import Path

ROOT = Path(__file__).parent.parent
SKILL = ROOT / "skills" / "workflow-dependency-upgrade" / "SKILL.md"


def _body() -> str:
    return SKILL.read_text(encoding="utf-8")


def _section(start_heading: str, end_heading: str) -> str:
    body = _body()
    return body.split(start_heading, maxsplit=1)[1].split(end_heading, maxsplit=1)[0]


def test_pi_catalog_review_follows_lockfile_regeneration_before_build() -> None:
    phase_2 = _section("### Phase 2", "### Phase 3").lower()

    assert phase_2.index("regenerate") < phase_2.index("catalog")


def test_pi_catalog_review_makes_unchanged_data_a_no_op() -> None:
    phase_2 = _section("### Phase 2", "### Phase 3").lower()

    assert "no-op" in phase_2
    assert "no catalog" in phase_2 or "unchanged" in phase_2


def test_pi_catalog_review_allows_explicit_snapshot_acknowledgement() -> None:
    phase_2 = _section("### Phase 2", "### Phase 3").lower()

    assert "acknowledge" in phase_2
    assert "snapshot" in phase_2
    assert "why" in phase_2 or "reason" in phase_2


def test_pi_catalog_review_requires_same_pr_policy_doc_sync_when_repointing() -> None:
    phase_2 = _section("### Phase 2", "### Phase 3").lower()

    assert "re-point" in phase_2
    assert "same pr" in phase_2 or "same-pr" in phase_2
    assert "test" in phase_2
    assert "document" in phase_2


def test_pi_catalog_ratchet_is_named_in_breakage_triage_and_matrix() -> None:
    phase_4 = _section("### Phase 4", "### Phase 5").lower()
    matrix = _section("## Ecosystem command matrix", "## Common mistakes").lower()

    assert "catalog" in phase_4 and "phase 2" in phase_4
    assert "pi" in matrix and "catalog" in matrix
    assert "phase 2" in matrix and "re-point-or-acknowledge" in matrix
