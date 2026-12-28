"""Tests for bin/swe-workbench-address-feedback-fetch.

Unit tests import the pure eligibility helpers directly (SourceFileLoader, mirroring
test_result_check_script.py's precedent for a python bin/ module). Behavioral tests
drive the script as a subprocess against a PATH-scoped, call-index-driven `gh` stub —
extends test_pr_review_submit_script.py's STUB_BODY convention (each `gh` invocation
consumes the next canned response from an ordered list, recording its argv/stdin for
later inspection) down through the real bin/swe-workbench-preflight-pr,
bin/swe-workbench-fetch-pr, and bin/swe-workbench-gh-timeout siblings — only the
final `gh` binary itself is stubbed, so the whole real wrapper chain is exercised.

The 6 fixture cases from the jq program this replaces (test_workflow_address_feedback_skill.py's
now-deleted _run_pr_comments_filter tests) are ported verbatim as unit-test inputs/outputs
against compute_pr_comment_eligibility — a characterization-test migration, not a coverage loss.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "bin" / "swe-workbench-address-feedback-fetch"
PR_REVIEW_SUBMIT = ROOT / "bin" / "swe-workbench-pr-review-submit"
SWEEP_RESIDUALS = ROOT / "bin" / "swe-workbench-sweep-residuals"
STATE_DIR = Path("/tmp/swe-workbench-address-feedback")


def _load_module():
    loader = SourceFileLoader("address_feedback_fetch", str(SCRIPT))
    spec = importlib.util.spec_from_file_location("address_feedback_fetch", SCRIPT, loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules["address_feedback_fetch"] = module
    spec.loader.exec_module(module)
    return module


aff = _load_module()


def _load_pr_review_submit_module():
    loader = SourceFileLoader("pr_review_submit_for_aff", str(PR_REVIEW_SUBMIT))
    spec = importlib.util.spec_from_file_location("pr_review_submit_for_aff", PR_REVIEW_SUBMIT, loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules["pr_review_submit_for_aff"] = module
    spec.loader.exec_module(module)
    return module


prs = _load_pr_review_submit_module()


_ISSUED_PR_NUMBERS: list[str] = []


def _unique_n() -> str:
    number = str(20_000_000 + int.from_bytes(os.urandom(3), "big"))
    _ISSUED_PR_NUMBERS.append(number)
    return number


def _cleanup_state_files(pr: str, scope: str | None = None) -> None:
    """Remove the un-scoped state files for `pr`, and — when the test passed --repo — the
    repo-scoped spelling too (`scope` is the slug prefix, e.g. `7-octocat-widgets`)."""
    prefixes = [str(pr)] if scope is None else [str(pr), f"{scope}-{pr}"]
    for prefix in prefixes:
        for suffix in (".json", "-threads.json", "-pr-comments.json", "-triage.json",
                       "-own-threads.json", "-own-pr-comments.json"):
            (STATE_DIR / f"{prefix}{suffix}").unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _no_leaked_state_files():
    """These tests write the real /tmp state dir under a random PR number, and the script
    names the files by repo slug when --repo is passed. Fail on any file a test leaves for
    a number it was issued, so a cleanup that misses a spelling shows up here and not as
    debris in /tmp (the files are reaped first, so a failing run leaves none behind)."""
    issued_before = len(_ISSUED_PR_NUMBERS)
    yield
    leaked = [p for n in _ISSUED_PR_NUMBERS[issued_before:] for p in STATE_DIR.glob(f"*{n}*")]
    names = sorted(p.name for p in leaked)
    for path in leaked:
        path.unlink(missing_ok=True)
    assert not names, f"test left state files in {STATE_DIR}: {names}"


# ── Existence / syntax ───────────────────────────────────────────────────────


def test_script_exists_and_executable():
    assert SCRIPT.exists(), "bin/swe-workbench-address-feedback-fetch must exist"
    assert os.access(SCRIPT, os.X_OK), "bin/swe-workbench-address-feedback-fetch must be executable (chmod +x)"


def test_script_compiles():
    import py_compile

    py_compile.compile(str(SCRIPT), doraise=True)


# ── Snapshot path parity with swe-workbench-sweep-residuals' hardcoded literals ──


def test_snapshot_paths_match_sweep_residuals_hardcoded_literals():
    """sweep-residuals hardcodes these paths for its own merged-PR backstop sweep —
    both spellings must stay byte-identical or that sweep silently stops reaping
    this flow's state files: the legacy un-scoped names ($N) and the scoped
    names (${SCOPE_STEM}, literal in sweep's Block A candidate array)."""
    pr = "424242"
    threads_path = STATE_DIR / f"{pr}-threads.json"
    pr_comments_path = STATE_DIR / f"{pr}-pr-comments.json"
    pr_json_path = STATE_DIR / f"{pr}.json"

    sweep_text = SWEEP_RESIDUALS.read_text()
    for suffix in (".json", "-threads.json", "-pr-comments.json"):
        assert f'"$ADDR_FEEDBACK_DIR/$N{suffix}"' in sweep_text, (
            f"legacy candidate for {suffix} drifted — sweep-residuals must keep reaping it"
        )
        assert f'"$ADDR_FEEDBACK_DIR/${{SCOPE_STEM}}{suffix}"' in sweep_text, (
            f"scoped candidate for {suffix} drifted — sweep-residuals must reap the slugged spelling"
        )

    assert str(pr_json_path) == f"/tmp/swe-workbench-address-feedback/{pr}.json"
    assert str(threads_path) == f"/tmp/swe-workbench-address-feedback/{pr}-threads.json"
    assert str(pr_comments_path) == f"/tmp/swe-workbench-address-feedback/{pr}-pr-comments.json"


# ── Unit: compute_thread_eligibility ──────────────────────────────────────────


def _thread(*, is_resolved=False, reply_authors=()):
    return {
        "id": "T1",
        "isResolved": is_resolved,
        "path": "a.py",
        "line": 1,
        "startLine": None,
        "comments": {
            "nodes": [
                {"id": "c0", "databaseId": 1, "body": "opening", "author": {"login": "reviewer"}},
                *[
                    {"id": f"c{i}", "databaseId": i + 1, "body": "reply", "author": {"login": a}}
                    for i, a in enumerate(reply_authors)
                ],
            ]
        },
    }


def test_thread_resolved_is_ineligible():
    eligible, reason = aff.compute_thread_eligibility(_thread(is_resolved=True), "owner-login")
    assert eligible is False
    assert reason == "resolved"


def test_thread_unresolved_no_replies_is_eligible():
    eligible, reason = aff.compute_thread_eligibility(_thread(is_resolved=False), "owner-login")
    assert eligible is True
    assert reason is None


def test_thread_unresolved_owner_reply_is_already_clarified():
    eligible, reason = aff.compute_thread_eligibility(
        _thread(is_resolved=False, reply_authors=["owner-login"]), "owner-login"
    )
    assert eligible is False
    assert reason == "already-clarified"


def test_thread_opening_comment_by_current_user_does_not_count_as_reply():
    """nodes[0] is the thread-opening comment — even if authored by $CURRENT_USER, it
    must not itself mark the thread already-clarified (only nodes[1:] replies count)."""
    node = {
        "id": "T2",
        "isResolved": False,
        "path": "a.py",
        "line": 1,
        "startLine": None,
        "comments": {"nodes": [{"id": "c0", "databaseId": 1, "body": "opening", "author": {"login": "owner-login"}}]},
    }
    eligible, reason = aff.compute_thread_eligibility(node, "owner-login")
    assert eligible is True
    assert reason is None


def test_thread_unresolved_other_reply_is_eligible():
    eligible, reason = aff.compute_thread_eligibility(
        _thread(is_resolved=False, reply_authors=["someone-else"]), "owner-login"
    )
    assert eligible is True
    assert reason is None


# ── Unit: marked review-finding batches ─────────────────────────────────────


def _review_finding_batch(*sections: tuple[int, str]) -> str:
    marked = [f"<!-- swe-workbench:review-finding:{finding_id} -->\n{body}" for finding_id, body in sections]
    return "<!-- swe-workbench:review-findings -->\n\n" + "\n\n---\n\n".join(marked)


def _pr_comment(comment_id: int, body: str) -> dict:
    return {
        "id": comment_id,
        "user": {"login": "reviewer", "type": "User"},
        "body": body,
        "created_at": "2026-01-01T00:00:00Z",
    }


def test_parse_review_finding_batch_projects_exact_bodies_and_keys():
    comment = _pr_comment(42, _review_finding_batch((2, "first body"), (7, "second body")))

    projections = aff.parse_review_finding_batch(comment)

    assert [projection["body"] for projection in projections] == ["first body", "second body"]
    assert [
        (projection["parent_comment_id"], projection["finding_id"], projection["triage_key"], projection["handled_marker"])
        for projection in projections
    ] == [
        (42, 2, "prcomment:42:finding:2", "<!-- swe-workbench:handled:42:finding:2 -->"),
        (42, 7, "prcomment:42:finding:7", "<!-- swe-workbench:handled:42:finding:7 -->"),
    ]
    assert all(projection["id"] == 42 for projection in projections)


@pytest.mark.parametrize(
    "body",
    [
        "<!-- swe-workbench:review-finding:2 -->\nnot a batch",
        "<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->\nbody",
        _review_finding_batch((2, "first"), (2, "duplicate")),
        _review_finding_batch((7, "first"), (2, "descending")),
        "<!-- swe-workbench:review-findings -->\n\ntext <!-- swe-workbench:review-finding:2 -->",
        "<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->",
    ],
)
def test_parse_review_finding_batch_rejects_malformed_input(body):
    assert aff.parse_review_finding_batch(_pr_comment(42, body)) is None


def test_parse_review_finding_batch_rejects_oversized_finding_id():
    """A hostile >9-digit marker must be malformed input, never an int() crash —
    Python's int/str conversion limit raises ValueError past ~4300 digits, which
    would otherwise abort the entire fetch. The digit run stays a string here so
    the test itself never performs a bounded int conversion."""
    body = _review_finding_batch(("9" * 4_301, "body"))

    assert aff.parse_review_finding_batch(_pr_comment(42, body)) is None


def test_parse_review_finding_batch_absorbs_trailing_separator_into_last_body():
    """A trailing separator not followed by a marker is byte-identical to a
    horizontal rule inside the last finding's body — the format cannot
    distinguish them, so the text is absorbed rather than rejected."""
    body = _review_finding_batch((2, "first")) + "\n\n---\n\nleftover"

    projections = aff.parse_review_finding_batch(_pr_comment(42, body))

    assert [projection["body"] for projection in projections] == ["first\n\n---\n\nleftover"]


def test_parse_review_finding_batch_preserves_horizontal_rules_inside_a_finding():
    comment = _pr_comment(42, _review_finding_batch((2, "first\n\n---\n\nstill first"), (7, "second")))

    projections = aff.parse_review_finding_batch(comment)

    assert [projection["body"] for projection in projections] == ["first\n\n---\n\nstill first", "second"]


# ── Unit: trailing finding-key marker is hidden from display ────────────────

_KEY_LINE = "<!-- swe-workbench:finding-key:v1:0123456789abcdef -->"


def test_strip_finding_key_markers_removes_only_the_marker_line():
    assert aff.strip_finding_key_markers(f"body text\n{_KEY_LINE}") == "body text"
    assert aff.strip_finding_key_markers(f"body text\r\n{_KEY_LINE}\r\n") == "body text"
    assert aff.strip_finding_key_markers("no marker here") == "no marker here"


def test_strip_finding_key_markers_leaves_an_inline_mention_alone():
    inline = f"quoting {_KEY_LINE} inside a sentence"
    assert aff.strip_finding_key_markers(inline) == inline


def test_key_marker_is_not_a_review_marker():
    assert aff._ANY_REVIEW_MARKER_LINE_RE.search(_KEY_LINE) is None


def test_parse_review_finding_batch_strips_key_markers_from_projected_bodies():
    comment = _pr_comment(
        42, _review_finding_batch((2, f"first body\n{_KEY_LINE}"), (7, f"second body\n{_KEY_LINE}"))
    )

    projections = aff.parse_review_finding_batch(comment)

    assert [projection["body"] for projection in projections] == ["first body", "second body"]


def test_thread_bodies_have_the_key_marker_stripped_before_display():
    node = {"id": "T", "comments": {"nodes": [{"id": "c", "body": f"finding text\n{_KEY_LINE}"}]}}

    cleaned = aff.strip_thread_key_markers(node)

    assert cleaned["comments"]["nodes"][0]["body"] == "finding text"
    assert node["comments"]["nodes"][0]["body"].endswith(_KEY_LINE), "input node must not be mutated"


def test_legacy_projection_of_a_malformed_batch_hides_the_key_marker():
    comment = _pr_comment(9, f"<!-- swe-workbench:review-findings -->\n\nbroken\n{_KEY_LINE}")

    projected = aff.project_legacy_pr_comment(comment)

    assert _KEY_LINE not in projected["body"]


# ── Unit: review-body finding batches ───────────────────────────────────────


def _review_body_batch(summary: str, *sections: tuple[int, str]) -> str:
    return summary.rstrip("\n") + "\n\n" + _review_finding_batch(*sections)


def _review(review_id: int, body: str, *, login: str = "reviewer", state: str = "COMMENTED",
            submitted_at: str | None = "2026-01-01T00:00:00Z", user_type: str = "User") -> dict:
    return {
        "id": review_id,
        "user": {"login": login, "type": user_type},
        "body": body,
        "state": state,
        "submitted_at": submitted_at,
        "html_url": f"https://github.com/o/r/pull/1#pullrequestreview-{review_id}",
    }


def test_parse_review_body_batch_projects_findings_with_review_identity():
    summary = "**Review Decision: COMMENT**\n\n_Reviewed by `bot`_. Posted 0 inline comment(s) and 2 PR-level note(s), deduped 0."
    review = _review(77, _review_body_batch(summary, (2, f"first body\n{_KEY_LINE}"), (7, "second body")))

    projections = aff.parse_review_body_batch(review)

    assert [projection["body"] for projection in projections] == ["first body", "second body"]
    assert [
        (p["parent_comment_id"], p["finding_id"], p["triage_key"], p["handled_marker"], p["created_at"])
        for p in projections
    ] == [
        ("review-77", 2, "review:77:finding:2", "<!-- swe-workbench:handled:review-77:finding:2 -->", "2026-01-01T00:00:00Z"),
        ("review-77", 7, "review:77:finding:7", "<!-- swe-workbench:handled:review-77:finding:7 -->", "2026-01-01T00:00:00Z"),
    ]
    assert all(projection["id"] == 77 for projection in projections)


@pytest.mark.parametrize(
    "body",
    [
        "summary only, no batch at all",
        "summary\n\n<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->\nbody",
        _review_body_batch("summary", (7, "first"), (2, "descending")),
        _review_body_batch("summary", (2, "first"), (2, "duplicate")),
        "summary text <!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->\nbody",
        "summary\n\n<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->",
        "<!-- swe-workbench:review-finding:1 -->\nstray marker\n\n" + _review_finding_batch((2, "body")),
    ],
)
def test_parse_review_body_batch_rejects_malformed_input(body):
    assert aff.parse_review_body_batch(_review(77, body)) is None


def test_parse_review_body_batch_rejects_non_integer_or_missing_ids_and_bodies():
    batch = _review_body_batch("summary", (2, "body"))
    assert aff.parse_review_body_batch({**_review(77, batch), "id": "77"}) is None
    assert aff.parse_review_body_batch({**_review(77, batch), "id": 0}) is None
    assert aff.parse_review_body_batch({**_review(77, batch), "body": None}) is None


def test_parse_review_body_batch_shares_the_section_cap():
    over = [(index, f"body {index}") for index in range(1, aff.MAX_BATCH_SECTIONS + 2)]
    assert aff.parse_review_body_batch(_review(77, _review_body_batch("summary", *over))) is None


def test_parse_review_body_batch_preserves_horizontal_rules_inside_a_finding():
    review = _review(77, _review_body_batch("summary", (2, "first\n\n---\n\nstill first"), (7, "second")))

    projections = aff.parse_review_body_batch(review)

    assert [projection["body"] for projection in projections] == ["first\n\n---\n\nstill first", "second"]


def test_review_batches_become_eligible_items_through_the_shared_eligibility_path():
    reviews = [_review(77, _review_body_batch("summary", (2, "first"), (7, "second")))]

    result = aff.compute_pr_comment_eligibility([], author="pr-author", me="runner", reviews=reviews)

    assert [(item["triage_key"], item["eligible"]) for item in result] == [
        ("review:77:finding:2", True),
        ("review:77:finding:7", True),
    ]


def test_malformed_review_batch_surfaces_as_one_legacy_item():
    body = "summary\n\n<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->"

    result = aff.compute_pr_comment_eligibility([], author="pr-author", me="runner", reviews=[_review(77, body)])

    assert len(result) == 1
    assert (result[0]["triage_key"], result[0]["handled_marker"], result[0]["finding_id"]) == (
        "review:77", "<!-- swe-workbench:handled:review-77 -->", None,
    )
    assert result[0]["eligible"] is True


def test_plain_review_bodies_are_not_pr_feedback_items():
    reviews = [_review(77, "LGTM with nits"), _review(78, "")]
    assert aff.compute_pr_comment_eligibility([], author="pr-author", me="runner", reviews=reviews) == []


def test_bot_and_pending_reviews_are_skipped():
    batch = _review_body_batch("summary", (2, "body"))
    reviews = [
        _review(1, batch, login="helper[bot]"),
        _review(2, batch, user_type="Bot"),
        _review(3, batch, state="PENDING", submitted_at=None),
    ]
    assert aff.compute_pr_comment_eligibility([], author="pr-author", me="runner", reviews=reviews) == []


def test_owner_handled_marker_makes_one_review_finding_ineligible():
    reviews = [_review(77, _review_body_batch("summary", (2, "first"), (7, "second")))]
    owner_reply = {
        **_pr_comment(900, "done\n\n<!-- swe-workbench:handled:review-77:finding:2 -->"),
        "user": {"login": "pr-author", "type": "User"},
        "created_at": "2026-01-02T00:00:00Z",
    }

    result = aff.compute_pr_comment_eligibility([owner_reply], author="pr-author", me="runner", reviews=reviews)

    assert [(item["finding_id"], item["eligible"]) for item in result] == [(2, False), (7, True)]


def test_generic_review_handled_marker_covers_every_finding_of_that_review():
    reviews = [_review(77, _review_body_batch("summary", (2, "first"), (7, "second")))]
    owner_reply = {
        **_pr_comment(900, "done\n\n<!-- swe-workbench:handled:review-77 -->"),
        "user": {"login": "pr-author", "type": "User"},
        "created_at": "2026-01-02T00:00:00Z",
    }

    result = aff.compute_pr_comment_eligibility([owner_reply], author="pr-author", me="runner", reviews=reviews)

    assert [item["eligible"] for item in result] == [False, False]


def test_issue_comment_and_review_with_the_same_numeric_id_never_collide():
    """Both id spaces are independent integers: handling issue comment 77 must not hide review 77, and
    the reverse."""
    comment_batch = _pr_comment(77, _review_finding_batch((2, "comment finding")))
    review = _review(77, _review_body_batch("summary", (2, "review finding")))
    handled_comment = {
        **_pr_comment(901, "ok\n\n<!-- swe-workbench:handled:77:finding:2 -->"),
        "user": {"login": "pr-author", "type": "User"},
        "created_at": "2026-01-02T00:00:00Z",
    }
    handled_review = {
        **_pr_comment(902, "ok\n\n<!-- swe-workbench:handled:review-77:finding:2 -->"),
        "user": {"login": "pr-author", "type": "User"},
        "created_at": "2026-01-02T00:00:00Z",
    }

    only_comment_handled = aff.compute_pr_comment_eligibility(
        [comment_batch, handled_comment], author="pr-author", me="runner", reviews=[review],
    )
    only_review_handled = aff.compute_pr_comment_eligibility(
        [comment_batch, handled_review], author="pr-author", me="runner", reviews=[review],
    )

    by_key = lambda result: {item["triage_key"]: item["eligible"] for item in result}
    assert by_key(only_comment_handled) == {"prcomment:77:finding:2": False, "review:77:finding:2": True}
    assert by_key(only_review_handled) == {"prcomment:77:finding:2": True, "review:77:finding:2": False}


def test_review_findings_after_an_owner_manual_reply_are_not_resurrected():
    reviews = [_review(77, _review_body_batch("summary", (2, "first")), submitted_at="2026-01-01T00:00:00Z")]
    manual_reply = {
        **_pr_comment(903, "I took care of this by hand"),
        "user": {"login": "pr-author", "type": "User"},
        "created_at": "2026-01-03T00:00:00Z",
    }

    result = aff.compute_pr_comment_eligibility([manual_reply], author="pr-author", me="runner", reviews=reviews)

    assert [item["eligible"] for item in result] == [False]


def test_reviews_argument_defaults_to_none_for_existing_callers():
    assert aff.compute_pr_comment_eligibility([], author="a", me="b") == []


# ── Unit: compute_pr_comment_eligibility (ported jq-program fixtures) ────────


def test_pr_comments_drops_bots_and_author():
    comments = [
        {"id": 1, "user": {"login": "some-bot", "type": "Bot"}, "body": "lgtm", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 2, "user": {"login": "renovate[bot]", "type": "User"}, "body": "bump", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 3, "user": {"login": "pr-author", "type": "User"}, "body": "self note", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 4, "user": {"login": "reviewer1", "type": "User"}, "body": "please fix X", "created_at": "2026-01-01T00:00:00Z"},
    ]
    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="pr-author")
    ids = {c["id"] for c in result}
    assert ids == {4}, f"bot/[bot]/author comments must be dropped entirely; got ids {ids}"
    assert result[0]["eligible"] is True


def test_pr_comments_drops_current_user_on_non_author_run():
    """Regression: on a non-author run, the runner's own past marker-bearing reply
    must not resurface as a fresh triage candidate (duplicate-reply spam)."""
    comments = [
        {"id": 20, "user": {"login": "reviewer6", "type": "User"}, "body": "please fix V", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 21, "user": {"login": "maintainer-x", "type": "User"}, "body": "done\n\n<!-- swe-workbench:handled:20 -->", "created_at": "2026-01-02T00:00:00Z"},
    ]
    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="maintainer-x")
    by_id = {c["id"]: c for c in result}
    assert 21 not in by_id, "comment 21 was authored by $me and must be dropped as a candidate entirely"
    assert by_id[20]["eligible"] is False, "comment 20 must still be marker-deduped via owner comment 21's marker"


def test_pr_comments_marker_dedup():
    comments = [
        {"id": 5, "user": {"login": "reviewer2", "type": "User"}, "body": "please fix Y", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 6, "user": {"login": "pr-author", "type": "User"}, "body": "done\n\n<!-- swe-workbench:handled:5 -->", "created_at": "2026-01-02T00:00:00Z"},
    ]
    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="pr-author")
    by_id = {c["id"]: c for c in result}
    assert by_id[5]["eligible"] is False, "a comment whose own marker is present must be ineligible"


def test_pr_comments_marker_match_is_anchored():
    """Regression: a marker for id 1234 must not dedup-suppress unrelated id 123 (a
    numeric prefix) via an unanchored substring match."""
    comments = [
        {"id": 123, "user": {"login": "reviewer3", "type": "User"}, "body": "please fix Z", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 999, "user": {"login": "pr-author", "type": "User"}, "body": "done\n\n<!-- swe-workbench:handled:1234 -->", "created_at": "2026-01-02T00:00:00Z"},
    ]
    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="pr-author")
    by_id = {c["id"]: c for c in result}
    assert by_id[123]["eligible"] is True, (
        "comment 123 must stay eligible — the marker is for a different comment (1234) "
        "that merely shares a numeric prefix"
    )


def test_pr_comments_manual_reply_dedup():
    comments = [
        {"id": 7, "user": {"login": "reviewer4", "type": "User"}, "body": "please fix W", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 8, "user": {"login": "pr-author", "type": "User"}, "body": "thanks, will look", "created_at": "2026-01-02T00:00:00Z"},
    ]
    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="pr-author")
    by_id = {c["id"]: c for c in result}
    assert by_id[7]["eligible"] is False, (
        "a marker-less owner comment posted after the reviewer comment counts as a "
        "manual reply and must dedup-suppress it"
    )


def test_pr_comments_own_marker_replies_excluded_from_manual_heuristic():
    """A prior marker-bearing tool reply must not itself count as a 'manual reply'
    that over-suppresses a different, still-open reviewer comment posted before it."""
    comments = [
        {"id": 9, "user": {"login": "reviewer5", "type": "User"}, "body": "issue A", "created_at": "2026-01-01T00:00:00Z"},
        {"id": 10, "user": {"login": "reviewer5", "type": "User"}, "body": "issue B", "created_at": "2026-01-01T01:00:00Z"},
        {"id": 11, "user": {"login": "pr-author", "type": "User"}, "body": "done\n\n<!-- swe-workbench:handled:10 -->", "created_at": "2026-01-02T00:00:00Z"},
    ]
    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="pr-author")
    by_id = {c["id"]: c for c in result}
    assert by_id[10]["eligible"] is False, "comment 10's own marker must dedup-suppress it"
    assert by_id[9]["eligible"] is True, (
        "comment 9 must stay eligible — the only later owner comment is a marker-bearing "
        "tool reply for a different comment, which the manual-reply heuristic must ignore"
    )


def test_marked_batches_from_author_and_runner_bypass_identity_exclusion():
    comments = [
        {
            **_pr_comment(20, _review_finding_batch((2, "author finding"))),
            "user": {"login": "pr-author", "type": "User"},
        },
        {
            **_pr_comment(21, _review_finding_batch((3, "runner finding"))),
            "user": {"login": "runner", "type": "User"},
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")

    assert [(item["parent_comment_id"], item["finding_id"]) for item in result] == [(20, 2), (21, 3)]
    assert all(item["eligible"] is True for item in result)


def test_unmarked_author_and_runner_comments_remain_absent():
    comments = [
        {**_pr_comment(22, "author note"), "user": {"login": "pr-author", "type": "User"}},
        {**_pr_comment(23, "runner note"), "user": {"login": "runner", "type": "User"}},
    ]

    assert aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner") == []


def test_marked_third_party_batch_splits_while_unmarked_comment_stays_legacy():
    comments = [
        _pr_comment(24, _review_finding_batch((2, "first"), (7, "second"))),
        _pr_comment(25, "legacy"),
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")

    assert [(item["parent_comment_id"], item["finding_id"], item["triage_key"]) for item in result] == [
        (24, 2, "prcomment:24:finding:2"),
        (24, 7, "prcomment:24:finding:7"),
        (25, None, "prcomment:25"),
    ]


def test_malformed_batch_from_any_identity_surfaces_as_one_legacy_item():
    """A batch-shaped comment that fails strict parsing stays VISIBLE as one
    legacy item regardless of identity — invisible exclusion (the old author/
    runner fail-closed rule) gave a truncated self-review batch no triage entry
    and no transparency note, which is the fail-unsafe direction."""
    malformed = "<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->"
    comments = [
        {**_pr_comment(26, malformed), "user": {"login": "pr-author", "type": "User"}},
        _pr_comment(27, malformed),
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")

    assert [(item["parent_comment_id"], item["finding_id"]) for item in result] == [(26, None), (27, None)]


def test_malformed_batch_legacy_projection_strips_leading_provenance_markers():
    malformed = _review_finding_batch((2, "first body"), (3, ""))
    result = aff.compute_pr_comment_eligibility([_pr_comment(28, malformed)], author="pr-author", me="runner")

    assert len(result) == 1
    assert result[0]["finding_id"] is None
    assert result[0]["body"].startswith("first body")


def test_bot_marked_batch_remains_excluded():
    comment = {
        **_pr_comment(28, _review_finding_batch((2, "bot finding"))),
        "user": {"login": "review-bot", "type": "Bot"},
    }

    assert aff.compute_pr_comment_eligibility([comment], author="pr-author", me="runner") == []


def test_specific_handled_marker_suppresses_only_matching_projected_finding():
    comments = [
        _pr_comment(29, _review_finding_batch((2, "first"), (7, "second"))),
        {
            **_pr_comment(30, "done\n\n<!-- swe-workbench:handled:29:finding:2 -->"),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-02T00:00:00Z",
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")
    by_finding = {item["finding_id"]: item for item in result}

    assert by_finding[2]["eligible"] is False
    assert by_finding[7]["eligible"] is True


def test_generic_handled_marker_suppresses_every_projected_finding():
    comments = [
        _pr_comment(31, _review_finding_batch((2, "first"), (7, "second"))),
        {
            **_pr_comment(32, "done\n\n<!-- swe-workbench:handled:31 -->"),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-02T00:00:00Z",
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")

    assert all(item["eligible"] is False for item in result)


def test_generated_batches_and_handled_replies_do_not_count_as_manual_replies():
    comments = [
        _pr_comment(33, "open feedback"),
        {
            **_pr_comment(34, _review_finding_batch((2, "automated finding"))),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-02T00:00:00Z",
        },
        {
            **_pr_comment(35, "done\n\n<!-- swe-workbench:handled:34:finding:2 -->"),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-03T00:00:00Z",
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")
    by_parent = {item["parent_comment_id"]: item for item in result}

    assert by_parent[33]["eligible"] is True


def test_malformed_owner_batch_does_not_count_as_manual_reply():
    """An owner-posted batch that later fails strict parsing (human edit, truncation)
    must still count as automated origin — suppressing earlier third-party feedback
    as a "manual reply" hides real items; re-surfacing them is the safe direction."""
    malformed_batch = "<!-- swe-workbench:review-findings -->\n\n<!-- swe-workbench:review-finding:2 -->"
    comments = [
        _pr_comment(45, "open feedback"),
        {
            **_pr_comment(46, malformed_batch),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-02T00:00:00Z",
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")
    by_parent = {item["parent_comment_id"]: item for item in result}

    assert by_parent[45]["eligible"] is True, (
        "a malformed owner batch is still tool-origin — it must not suppress earlier "
        "third-party feedback via the manual-reply heuristic"
    )


def test_producer_rendered_batch_round_trips_with_noncontiguous_ids():
    rows = prs.assign_finding_ids([
        {"severity": "High", "issue": f"finding {index}", "why": "why", "fix": "fix", "anchor": "pr-level"}
        for index in range(1, 8)
    ])
    body = prs.render_pr_level_batch([rows[1], rows[6]])

    projections = aff.parse_review_finding_batch(_pr_comment(36, body))

    assert [(item["finding_id"], item["body"].splitlines()[0]) for item in projections] == [
        (2, "**High** — finding 2"),
        (7, "**High** — finding 7"),
    ]


def test_allowed_inline_marker_mention_round_trips_without_hiding_third_party_feedback():
    row = prs.assign_finding_ids([{
        "severity": "Low", "issue": "owner finding",
        "why": "mention <!-- swe-workbench:handled:123 --> safely", "fix": "fix",
        "anchor": "pr-level",
    }])[0]
    assert prs._finding_problem(row) is None
    owner_batch = {**_pr_comment(51, prs.render_pr_level_batch([row])), "user": {"login": "pr-author", "type": "User"}}
    third_party = _pr_comment(52, "third-party feedback")

    result = aff.compute_pr_comment_eligibility([third_party, owner_batch], author="pr-author", me="runner")

    assert [(item["parent_comment_id"], item["finding_id"], item["eligible"]) for item in result] == [
        (52, None, True), (51, 1, True),
    ]


def test_producer_mixed_partition_batch_round_trips_in_ascending_order():
    """main() posts `pr_level_findings + demoted` in that order — when a lower-ID
    inline row is demoted next to an original higher-ID pr-level row, the batch
    must still render in ascending finding-ID order or the strict consumer
    rejects the whole batch (silent loss for author/runner batches)."""
    rows = prs.assign_finding_ids([
        {
            "severity": "High", "issue": "demoted inline", "why": "w", "fix": "f",
            "anchor": "inline", "path": "src.py", "line": 2,
        },
        {
            "severity": "Low", "issue": "original pr-level", "why": "w", "fix": "f",
            "anchor": "pr-level", "path": None, "line": None,
        },
    ])
    _inline, pr_level = prs.partition_findings(rows)
    demoted = [rows[0]]  # simulate the out-of-diff demotion of the inline row

    body = prs.render_pr_level_batch(pr_level + demoted)  # main()'s concatenation order

    projections = aff.parse_review_finding_batch(_pr_comment(50, body))

    assert [projection["finding_id"] for projection in projections] == [1, 2]


def test_producer_rendered_horizontal_rules_round_trip_inside_findings():
    """The producer's free-text fields may legitimately contain horizontal rules,
    which are byte-identical to the batch separator — a rule inside (or ending) a
    rendered finding must never split that finding off from its marker."""
    rows = prs.assign_finding_ids([
        {
            "severity": "High", "issue": "interior rule",
            "why": "before\n\n---\n\nafter", "fix": "fix-a", "anchor": "pr-level",
        },
        {
            "severity": "Low", "issue": "trailing rule",
            "why": "why-b", "fix": "ends with rule\n\n---", "anchor": "pr-level",
        },
        {
            "severity": "Low", "issue": "third",
            "why": "why-c", "fix": "fix-c", "anchor": "pr-level",
        },
    ])
    body = prs.render_pr_level_batch(rows)

    projections = aff.parse_review_finding_batch(_pr_comment(44, body))

    assert [item["finding_id"] for item in projections] == [1, 2, 3]
    assert projections[0]["body"].count("\n\n---\n\n") >= 1, "the interior rule must stay inside finding 1"
    assert projections[1]["body"].endswith("---"), "finding 2's trailing rule must stay inside finding 2"


def test_parse_review_finding_batch_caps_section_count():
    """A hostile ~65KB comment of tiny sections must not project a thousand-plus
    triage items — beyond the cap the batch is malformed and degrades to a single
    legacy item, restoring per-comment bounding."""
    at_cap = _review_finding_batch(*((index, f"body {index}") for index in range(1, 51)))
    over_cap = _review_finding_batch(*((index, f"body {index}") for index in range(1, 52)))

    assert len(aff.parse_review_finding_batch(_pr_comment(51, at_cap))) == 50
    assert aff.parse_review_finding_batch(_pr_comment(52, over_cap)) is None


def test_over_cap_third_party_batch_degrades_to_one_legacy_item():
    over_cap = _review_finding_batch(*((index, f"body {index}") for index in range(1, 52)))
    comments = [_pr_comment(53, over_cap)]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")

    assert [(item["parent_comment_id"], item["finding_id"]) for item in result] == [(53, None)]


def test_handled_markers_with_realistic_ten_digit_ids_stay_automated_and_suppress():
    """Real GitHub issue-comment databaseIds are 10 digits — the tool's own
    handled replies must classify as automated AND suppress their target for
    both the legacy and the :finding: marker forms."""
    comments = [
        _pr_comment(6096635343, "feedback with a realistic id"),
        _pr_comment(6096635344, "older neighbor"),
        {
            **_pr_comment(6096635345, "done\n\n<!-- swe-workbench:handled:6096635343 -->"),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-02T00:00:00Z",
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")
    by_parent = {item["parent_comment_id"]: item for item in result}

    assert by_parent[6096635343]["eligible"] is False, "the 10-digit handled marker must still suppress its target"
    assert by_parent[6096635344]["eligible"] is True, "the reply must classify as automated, not a manual reply"

    finding_form_reply = {
        "id": 6096635346,
        "user": {"login": "pr-author", "type": "User"},
        "body": "done\n\n<!-- swe-workbench:handled:6096635343:finding:2 -->",
        "created_at": "2026-01-02T00:00:00Z",
    }
    assert aff._is_automated_owner_comment(finding_form_reply) is True


def test_inline_or_crlf_tool_reply_classifies_automated_not_manual():
    """Classification must be fail-safe: a tool reply whose marker is inline or
    CRLF-terminated is still tool-origin — classifying it manual would suppress
    (hide) every older item, and re-surfacing is the safe direction."""
    inline_reply = {
        **_pr_comment(103, "done <!-- swe-workbench:handled:100 --> inline"),
        "user": {"login": "pr-author", "type": "User"},
        "created_at": "2026-01-02T00:00:00Z",
    }
    comments = [
        _pr_comment(100, "feedback A"),
        _pr_comment(101, "feedback B"),
        inline_reply,
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")
    by_parent = {item["parent_comment_id"]: item for item in result}

    assert by_parent[101]["eligible"] is True, "an inline-marker tool reply must not count as a manual reply"
    assert by_parent[100]["eligible"] is True, "suppression still requires the whole-line marker form"

    crlf_reply = {
        **_pr_comment(104, "done\r\n\r\n<!-- swe-workbench:handled:100 -->\r\n"),
        "user": {"login": "pr-author", "type": "User"},
        "created_at": "2026-01-03T00:00:00Z",
    }
    assert aff._is_automated_owner_comment(crlf_reply) is True
    assert aff._marker_on_own_line("<!-- swe-workbench:handled:100 -->", crlf_reply["body"]) is True, (
        "a CRLF-terminated marker line must still satisfy whole-line suppression"
    )


def test_over_cap_author_batch_surfaces_as_one_legacy_item():
    """An over-cap marked batch from the PR author/runner must stay visible —
    invisible exclusion with no transparency note is the fail-unsafe direction."""
    over_cap = _review_finding_batch(*((index, f"body {index}") for index in range(1, 52)))
    comments = [
        {
            **_pr_comment(54, over_cap),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-01T00:00:00Z",
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")

    assert [(item["parent_comment_id"], item["finding_id"]) for item in result] == [(54, None)]


def test_producer_and_consumer_batch_caps_agree():
    """The producer chunks at the exact size the consumer rejects beyond — any
    disagreement silently makes oversized self-review batches untriable."""
    assert prs.MAX_BATCH_ROWS == aff.MAX_BATCH_SECTIONS


def test_producer_built_review_body_round_trips_through_the_consumer():
    rows = prs.assign_finding_keys(
        prs.assign_finding_ids([
            {"severity": "High", "issue": f"issue {n}", "why": "why", "fix": "fix", "anchor": "pr-level"}
            for n in (1, 2, 3)
        ]),
        "a" * 40,
    )
    summary = "**Review Decision: COMMENT**\n\n_Reviewed by `bot`_. Posted 0 inline comment(s) and 3 PR-level note(s), deduped 0.\n"

    body, overflow = prs.build_review_body(summary, rows)
    projections = aff.parse_review_body_batch(_review(9, body))

    assert overflow == []
    assert [p["finding_id"] for p in projections] == [1, 2, 3]
    assert all("finding-key" not in p["body"] for p in projections)
    assert projections[0]["body"].startswith("**High** — issue 1")


def test_run_marker_in_a_review_body_does_not_disturb_batch_parsing():
    """The producer stamps a random run marker into the summary of every review body."""
    run_marker = "<!-- swe-workbench:review-run:0b1c2d3e-0000-4000-8000-000000000000 -->"
    rows = prs.assign_finding_ids([
        {"severity": "High", "issue": "issue", "why": "why", "fix": "fix", "anchor": "pr-level"},
    ])

    body, _ = prs.build_review_body(f"**Review Decision: COMMENT**\n\n{run_marker}\n", rows)

    assert aff._ANY_REVIEW_MARKER_LINE_RE.search(run_marker) is None
    projections = aff.parse_review_body_batch(_review(9, body))
    assert [p["finding_id"] for p in projections] == [1]


def test_quoted_marker_in_owner_reply_does_not_suppress_other_items():
    """The reply template quotes the first ~100 chars of an item body into the
    owner's own reply — a hostile comment whose opening text contains a handled
    marker for ANOTHER comment must not get that marker quoted into a suppressing
    position. Markers only count on their own line; a single-line blockquote can
    never satisfy that."""
    hostile_opening = "<!-- swe-workbench:handled:100 --> nailed you"
    comments = [
        _pr_comment(100, "legitimate feedback"),
        _pr_comment(200, hostile_opening),
        {
            **_pr_comment(300, f"> {hostile_opening}\n\nAddressed.\n\n<!-- swe-workbench:handled:200 -->"),
            "user": {"login": "pr-author", "type": "User"},
            "created_at": "2026-01-02T00:00:00Z",
        },
    ]

    result = aff.compute_pr_comment_eligibility(comments, author="pr-author", me="runner")
    by_parent = {item["parent_comment_id"]: item for item in result}

    assert by_parent[200]["eligible"] is False, "the reply's own-line marker handles comment 200"
    assert by_parent[100]["eligible"] is True, (
        "the marker quoted inside the blockquote is not on its own line and must not "
        "suppress comment 100"
    )


# ── Behavioral: call-index-driven gh stub (mirrors test_pr_review_submit_script.py) ──

STUB_BODY = '''#!/usr/bin/env python3
import json, os, sys

state_dir = os.environ["GH_STUB_STATE"]
responses = json.load(open(os.environ["GH_STUB_RESPONSES"]))
argv = sys.argv[1:]
if any("/pulls/" in a and a.endswith("/reviews") for a in argv):
    # Review reads are routed, not positional, so they never shift the call indices.
    reviews_file = os.environ.get("GH_STUB_REVIEWS", "")
    sys.stdout.write(open(reviews_file).read() if reviews_file and os.path.exists(reviews_file) else "")
    sys.exit(0)
count_file = os.path.join(state_dir, "count")
i = int(open(count_file).read()) if os.path.exists(count_file) else 0
open(count_file, "w").write(str(i + 1))
stdin_data = sys.stdin.read()
with open(os.path.join(state_dir, f"call-{i}.json"), "w") as f:
    json.dump({"argv": argv, "stdin": stdin_data}, f)
resp = responses[i] if i < len(responses) else {
    "stdout": "", "stderr": f"gh-stub: no response configured for call {i} (argv={argv})", "exit": 99,
}
sys.stdout.write(resp.get("stdout", ""))
sys.stderr.write(resp.get("stderr", ""))
sys.exit(resp.get("exit", 0))
'''


def _write_gh_stub(tmp_path: Path, responses: list[dict], reviews: list[dict] | None = None) -> tuple[Path, Path]:
    (tmp_path / "gh_reviews.txt").write_text("".join(json.dumps(r) + "\n" for r in (reviews or [])))
    stub_dir = tmp_path / "stubs"
    stub_dir.mkdir(exist_ok=True)
    stub = stub_dir / "gh"
    stub.write_text(STUB_BODY)
    stub.chmod(0o755)
    state_dir = tmp_path / "gh_state"
    state_dir.mkdir(exist_ok=True)
    (tmp_path / "gh_responses.json").write_text(json.dumps(responses))
    return stub_dir, state_dir


def _gh_calls(state_dir: Path) -> list[dict]:
    calls = []
    i = 0
    while (state_dir / f"call-{i}.json").exists():
        calls.append(json.loads((state_dir / f"call-{i}.json").read_text()))
        i += 1
    return calls


def _run(pr: str, *, stub_dir: Path, state_dir: Path, responses_file: Path,
         extra_args: list[str] | None = None, cwd: Path | None = None):
    env = dict(_CLEAN_ENV)
    env["PATH"] = f"{stub_dir}:{env.get('PATH', '/usr/bin:/bin')}"
    env["GH_STUB_STATE"] = str(state_dir)
    env["GH_STUB_RESPONSES"] = str(responses_file)
    env["GH_STUB_REVIEWS"] = str(responses_file.with_name("gh_reviews.txt"))
    # Fresh non-git cwd by default: no origin -> legacy un-scoped paths (what these
    # tests characterize); scoped runs pass --repo explicitly.
    with tempfile.TemporaryDirectory(prefix="aff-nogit-") as fresh:
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--pr", pr, *(extra_args or [])],
            capture_output=True, text=True, env=env,
            cwd=str(cwd if cwd is not None else fresh),
        )


def _ok(stdout="", exit=0, stderr=""):
    return {"stdout": stdout, "exit": exit, "stderr": stderr}


def _pr_view_response(pr: str, *, state="OPEN", branch="feature-x", author="pr-author"):
    return _ok(json.dumps({
        "state": state, "number": int(pr), "headRefName": branch, "baseRefName": "main",
        "headRefOid": "a" * 40, "title": "t", "body": "b",
        "author": {"login": author}, "reviewDecision": None,
    }))


def _preflight_responses(pr: str, *, state="OPEN", branch="feature-x", author="pr-author", owner="test-owner", repo="test-repo"):
    """The 4 canned gh calls preflight-pr always makes, in order: auth status, pr view,
    repo view --json owner, repo view --json name."""
    return [
        _ok(""),  # auth status
        _pr_view_response(pr, state=state, branch=branch, author=author),  # pr view
        _ok(owner + "\n"),  # repo view --json owner -q .owner.login
        _ok(repo + "\n"),  # repo view --json name -q .name
    ]


def _threads_page_response(nodes: list[dict], *, has_next_page=False, end_cursor=None):
    body = {
        "data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"endCursor": end_cursor, "hasNextPage": has_next_page},
            "nodes": nodes,
        }}}}
    }
    return _ok(json.dumps(body))


def _thread_node(*, id, path="a.py", line=1, is_resolved=False, author="reviewer", body="please fix"):
    return {
        "id": id, "isResolved": is_resolved, "path": path, "line": line, "startLine": None,
        "comments": {"nodes": [{"id": f"{id}-c0", "databaseId": 1, "body": body, "author": {"login": author}}]},
    }


def _pr_comments_response(comments: list[dict]):
    return _ok("\n".join(json.dumps(c) for c in comments) + ("\n" if comments else ""))


class TestOpenPrFullFetch:
    def test_pr_comment_counts_use_projected_findings(self, tmp_path):
        pr = _unique_n()
        comments = [
            _pr_comment(37, _review_finding_batch((2, "first"), (7, "second"))),
            {
                **_pr_comment(38, "done\n\n<!-- swe-workbench:handled:37:finding:2 -->"),
                "user": {"login": "pr-author", "type": "User"},
                "created_at": "2026-01-02T00:00:00Z",
            },
        ]
        responses = _preflight_responses(pr) + [
            _ok("me\n"), _threads_page_response([]), _pr_comments_response(comments),
        ]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["eligible_pr_comments"] == 1
            assert envelope["data"]["skipped_pr_comments"] == 1
            assert envelope["data"]["trusted_only"] is False
            written = json.loads(Path(envelope["data"]["pr_comments_path"]).read_text())
            assert [(item["finding_id"], item["eligible"]) for item in written] == [(2, False), (7, True)]
        finally:
            _cleanup_state_files(pr)

    def test_review_body_batches_are_projected_alongside_issue_comments(self, tmp_path):
        pr = _unique_n()
        comments = [_pr_comment(37, _review_finding_batch((1, "legacy-carrier finding")))]
        reviews = [_review(77, _review_body_batch("summary", (1, "review-carrier finding"), (2, "second")))]
        responses = _preflight_responses(pr) + [
            _ok("me\n"), _threads_page_response([]), _pr_comments_response(comments),
        ]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses, reviews=reviews)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["eligible_pr_comments"] == 3
            written = json.loads(Path(envelope["data"]["pr_comments_path"]).read_text())
            assert [item["triage_key"] for item in written] == [
                "prcomment:37:finding:1", "review:77:finding:1", "review:77:finding:2",
            ]
        finally:
            _cleanup_state_files(pr)

    def test_pagination_two_pages_of_threads(self, tmp_path):
        pr = _unique_n()
        page1 = _threads_page_response([_thread_node(id="T1")], has_next_page=True, end_cursor="CURSOR1")
        page2 = _threads_page_response([_thread_node(id="T2")], has_next_page=False)
        responses = _preflight_responses(pr) + [_ok("me\n"), page1, page2, _pr_comments_response([])]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["schema"] == "swb.address-feedback-fetch/1"
            assert envelope["status"] == "ok"
            assert envelope["data"]["eligible_threads"] == 2
            threads = json.loads(Path(envelope["data"]["threads_path"]).read_text())
            assert {t["id"] for t in threads} == {"T1", "T2"}
            calls = _gh_calls(state_dir)
            graphql_calls = [c for c in calls if len(c["argv"]) >= 2 and c["argv"][0] == "api" and c["argv"][1] == "graphql"]
            assert len(graphql_calls) == 2, "must issue exactly one gh call per reviewThreads page"
            assert any("after" in a for a in graphql_calls[1]["argv"]), (
                "the second page's call must pass the endCursor from page 1 as -F after=..."
            )
        finally:
            _cleanup_state_files(pr)

    def test_multi_line_rest_comments_all_captured(self, tmp_path):
        pr = _unique_n()
        comments = [
            {"id": 1, "user": {"login": "reviewer1", "type": "User"}, "body": "a", "created_at": "2026-01-01T00:00:00Z"},
            {"id": 2, "user": {"login": "reviewer2", "type": "User"}, "body": "b", "created_at": "2026-01-01T00:00:01Z"},
        ]
        responses = _preflight_responses(pr) + [
            _ok("me\n"), _threads_page_response([]), _pr_comments_response(comments),
        ]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["eligible_pr_comments"] == 2
            written = json.loads(Path(envelope["data"]["pr_comments_path"]).read_text())
            assert {c["id"] for c in written} == {1, 2}
        finally:
            _cleanup_state_files(pr)

    def test_empty_results_nothing_to_address(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [_ok("me\n"), _threads_page_response([]), _pr_comments_response([])]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["eligible_threads"] == 0
            assert envelope["data"]["eligible_pr_comments"] == 0
            assert envelope["data"]["nothing_to_address"] is True
            assert json.loads(Path(envelope["data"]["threads_path"]).read_text()) == []
            assert json.loads(Path(envelope["data"]["pr_comments_path"]).read_text()) == []
        finally:
            _cleanup_state_files(pr)

    def test_nothing_to_address_false_when_any_eligible_item_exists(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [
            _ok("me\n"), _threads_page_response([_thread_node(id="T1")]), _pr_comments_response([]),
        ]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["nothing_to_address"] is False
        finally:
            _cleanup_state_files(pr)

    def test_resume_available_reflects_triage_file_existence(self, tmp_path):
        pr = _unique_n()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        (STATE_DIR / f"{pr}-triage.json").write_text("{}")
        responses = _preflight_responses(pr) + [_ok("me\n"), _threads_page_response([]), _pr_comments_response([])]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["resume_available"] is True
        finally:
            _cleanup_state_files(pr)

    def test_snapshot_files_written_at_exact_hardcoded_paths(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [_ok("me\n"), _threads_page_response([]), _pr_comments_response([])]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["pr_json_path"] == f"/tmp/swe-workbench-address-feedback/{pr}.json"
            assert envelope["data"]["threads_path"] == f"/tmp/swe-workbench-address-feedback/{pr}-threads.json"
            assert envelope["data"]["pr_comments_path"] == f"/tmp/swe-workbench-address-feedback/{pr}-pr-comments.json"
            assert envelope["data"]["resume_triage_path"] == ""  # OPEN envelope, no resume point on disk
        finally:
            _cleanup_state_files(pr)


class TestNotOpenShortCircuit:
    def test_closed_pr_skips_paginated_fetch_entirely(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr, state="CLOSED")
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["status"] == "ok"
            assert envelope["data"]["state"] == "CLOSED"
            assert envelope["data"]["threads_path"] == ""
            assert envelope["data"]["pr_comments_path"] == ""
            calls = _gh_calls(state_dir)
            assert len(calls) == 4, (
                f"a non-OPEN PR must stop after preflight's 4 calls (auth/pr-view/repo-view x2), "
                f"got {len(calls)} calls: {calls}"
            )
        finally:
            _cleanup_state_files(pr)

    def test_merged_pr_reports_state_and_pr_level_fields(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr, state="MERGED")
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["state"] == "MERGED"
            assert envelope["data"]["pr_json_path"] == f"/tmp/swe-workbench-address-feedback/{pr}.json"
            assert envelope["data"]["pr_branch"] == "feature-x"
            assert envelope["data"]["nothing_to_address"] is True
        finally:
            _cleanup_state_files(pr)


class TestMalformedApiData:
    def test_non_json_graphql_response_fails_cleanly(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [_ok("me\n"), _ok("not json at all")]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode != 0
            assert result.stdout == ""
            assert "Traceback" not in result.stderr
            assert not (STATE_DIR / f"{pr}-threads.json").exists()
        finally:
            _cleanup_state_files(pr)

    def test_graphql_response_missing_expected_key_fails_cleanly(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [_ok("me\n"), _ok(json.dumps({"data": {"repository": None}}))]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode != 0
            assert result.stdout == ""
            assert "Traceback" not in result.stderr
        finally:
            _cleanup_state_files(pr)

    def test_malformed_pr_comment_line_fails_cleanly(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [_ok("me\n"), _threads_page_response([]), _ok("{not valid json}\n")]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode != 0
            assert result.stdout == ""
            assert "Traceback" not in result.stderr
            assert not (STATE_DIR / f"{pr}-pr-comments.json").exists()
        finally:
            _cleanup_state_files(pr)


class TestPartialNetworkFailure:
    def test_second_threads_page_failure_leaves_no_snapshot_files(self, tmp_path):
        pr = _unique_n()
        page1 = _threads_page_response([_thread_node(id="T1")], has_next_page=True, end_cursor="CURSOR1")
        page2_failure = {"stdout": "", "stderr": "gh: 502 Bad Gateway", "exit": 1}
        responses = _preflight_responses(pr) + [_ok("me\n"), page1, page2_failure]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode != 0
            assert result.stdout == ""
            assert not (STATE_DIR / f"{pr}-threads.json").exists(), (
                "a mid-pagination failure must never leave a partial/truncated snapshot file"
            )
            assert not (STATE_DIR / f"{pr}-pr-comments.json").exists()
        finally:
            _cleanup_state_files(pr)

    def test_pr_comments_fetch_failure_after_threads_succeed_leaves_no_comment_file(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [
            _ok("me\n"), _threads_page_response([]), {"stdout": "", "stderr": "gh: timeout", "exit": 124},
        ]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode != 0
            assert result.stdout == ""
            assert not (STATE_DIR / f"{pr}-pr-comments.json").exists()
        finally:
            _cleanup_state_files(pr)


class TestPreflightFailure:
    def test_auth_failure_exits_nonzero_no_stdout(self, tmp_path):
        pr = _unique_n()
        responses = [{"stdout": "", "stderr": "gh: not authenticated", "exit": 1}]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
            assert result.returncode != 0
            assert result.stdout == ""
            assert "Traceback" not in result.stderr
        finally:
            _cleanup_state_files(pr)


# ── CLI validation ───────────────────────────────────────────────────────────


def test_missing_pr_flag_exits_nonzero():
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, env=dict(_CLEAN_ENV))
    assert result.returncode != 0


def test_non_integer_pr_exits_nonzero_no_stdout():
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--pr", "abc"], capture_output=True, text=True, env=dict(_CLEAN_ENV),
    )
    assert result.returncode != 0
    assert result.stdout == ""


# ── Envelope round-trip through swe-workbench-result-check ───────────────────


def test_envelope_round_trips_through_result_check(tmp_path):
    pr = _unique_n()
    responses = _preflight_responses(pr) + [_ok("me\n"), _threads_page_response([]), _pr_comments_response([])]
    stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
    try:
        result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
        assert result.returncode == 0, result.stderr
        checker = ROOT / "bin" / "swe-workbench-result-check"
        checked = subprocess.run(
            [sys.executable, str(checker), "swb.address-feedback-fetch/1"],
            input=result.stdout, capture_output=True, text=True, env=dict(_CLEAN_ENV),
        )
        assert checked.returncode == 0, checked.stderr
    finally:
        _cleanup_state_files(pr)


# ── Repo-scoped state paths ────────────────────────────────────


class TestRepoScopedState:
    def test_explicit_repo_slugs_all_snapshot_paths(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr) + [_ok("me\n"), _threads_page_response([]), _pr_comments_response([])]
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                          responses_file=tmp_path / "gh_responses.json",
                          extra_args=["--repo", "octocat/widgets"])
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["pr_json_path"] == f"/tmp/swe-workbench-address-feedback/7-octocat-widgets-{pr}.json"
            assert envelope["data"]["threads_path"] == f"/tmp/swe-workbench-address-feedback/7-octocat-widgets-{pr}-threads.json"
            assert envelope["data"]["pr_comments_path"] == f"/tmp/swe-workbench-address-feedback/7-octocat-widgets-{pr}-pr-comments.json"
            assert Path(envelope["data"]["threads_path"]).exists()
            assert Path(envelope["data"]["pr_json_path"]).exists()
        finally:
            for suffix in (".json", "-threads.json", "-pr-comments.json", "-triage.json"):
                (STATE_DIR / f"7-octocat-widgets-{pr}{suffix}").unlink(missing_ok=True)

    def test_invalid_repo_value_rejected(self, tmp_path):
        pr = _unique_n()
        responses = _preflight_responses(pr, state="MERGED")
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                          responses_file=tmp_path / "gh_responses.json",
                          extra_args=["--repo", "bogus"])
            assert result.returncode == 1
            assert "invalid --repo" in result.stderr
        finally:
            _cleanup_state_files(pr)

    def test_resume_dual_reads_legacy_triage(self, tmp_path):
        """A pre-upgrade session left <N>-triage.json plus its paired <N>.json
        preflight snapshot attributing to this same repo; a scoped run must
        still see the resume point (dual-read), while writing slugged paths."""
        pr = _unique_n()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        (STATE_DIR / f"{pr}-triage.json").write_text("{}")
        (STATE_DIR / f"{pr}.json").write_text(json.dumps(
            {"url": f"https://github.com/test-owner/test-repo/pull/{pr}"}))
        responses = _preflight_responses(pr, state="MERGED")
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                          responses_file=tmp_path / "gh_responses.json",
                          extra_args=["--repo", "octocat/widgets"])
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["resume_available"] is True
        finally:
            _cleanup_state_files(pr, scope="7-octocat-widgets")

    def test_resume_skips_legacy_triage_from_a_different_repo(self, tmp_path):
        """A legacy <N>-triage.json left by an UNRELATED repository's
        earlier same-numbered PR must never be silently offered as a resume
        point — this is the collision the un-gated dual-read used to miss.
        The paired <N>.json here attributes to a foreign owner/repo, so the
        gate must reject it even though the triage file itself exists."""
        pr = _unique_n()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        (STATE_DIR / f"{pr}-triage.json").write_text(json.dumps({"foreign": "A"}))
        (STATE_DIR / f"{pr}.json").write_text(json.dumps(
            {"url": f"https://github.com/some-other-owner/some-other-repo/pull/{pr}"}))
        responses = _preflight_responses(pr, state="MERGED")
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                          responses_file=tmp_path / "gh_responses.json",
                          extra_args=["--repo", "octocat/widgets"])
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["resume_available"] is False
            assert envelope["data"]["resume_triage_path"] == ""
        finally:
            _cleanup_state_files(pr, scope="7-octocat-widgets")

    def test_resume_skips_legacy_triage_with_no_paired_preflight(self, tmp_path):
        """A legacy <N>-triage.json with no paired <N>.json preflight snapshot
        at all has no attribution signal — fail closed, same as every other
        unattributable legacy artifact in this scheme, rather than trusting
        the leftover by presence alone."""
        pr = _unique_n()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        (STATE_DIR / f"{pr}-triage.json").write_text(json.dumps({"orphan": "A"}))
        responses = _preflight_responses(pr, state="MERGED")
        stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
        try:
            result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                          responses_file=tmp_path / "gh_responses.json",
                          extra_args=["--repo", "octocat/widgets"])
            assert result.returncode == 0, result.stderr
            envelope = json.loads(result.stdout)
            assert envelope["data"]["resume_available"] is False
            assert envelope["data"]["resume_triage_path"] == ""
        finally:
            _cleanup_state_files(pr, scope="7-octocat-widgets")


def test_envelope_exposes_triage_path(tmp_path):
    """The skill's triage save/resume sites need the (possibly slugged) triage
    path without reconstructing naming logic — the envelope is the contract."""
    pr = _unique_n()
    responses = _preflight_responses(pr, state="MERGED")
    stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
    try:
        result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                      responses_file=tmp_path / "gh_responses.json",
                      extra_args=["--repo", "octocat/widgets"])
        assert result.returncode == 0, result.stderr
        envelope = json.loads(result.stdout)
        assert envelope["data"]["triage_path"] == f"/tmp/swe-workbench-address-feedback/7-octocat-widgets-{pr}-triage.json"
    finally:
        _cleanup_state_files(pr, scope="7-octocat-widgets")


def test_resume_triage_path_points_at_existing_file(tmp_path):
    """When the resume point exists only at the legacy spelling, the envelope
    must locate the data (resume_triage_path), not just flag it — triage_path
    keeps naming where new saves go."""
    pr = _unique_n()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    legacy = STATE_DIR / f"{pr}-triage.json"
    legacy.write_text(json.dumps({"t1": "A"}))
    (STATE_DIR / f"{pr}.json").write_text(json.dumps(
        {"url": f"https://github.com/test-owner/test-repo/pull/{pr}"}))
    responses = _preflight_responses(pr, state="MERGED")
    stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
    try:
        result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                      responses_file=tmp_path / "gh_responses.json",
                      extra_args=["--repo", "octocat/widgets"])
        assert result.returncode == 0, result.stderr
        envelope = json.loads(result.stdout)
        assert envelope["data"]["resume_available"] is True
        assert envelope["data"]["triage_path"] == f"/tmp/swe-workbench-address-feedback/7-octocat-widgets-{pr}-triage.json"
        assert envelope["data"]["resume_triage_path"] == str(legacy)
        assert Path(envelope["data"]["resume_triage_path"]).exists()
    finally:
        _cleanup_state_files(pr, scope="7-octocat-widgets")


# ── Trust filter (--trusted-only) ────────────────────────────────────────────

_FINDING = "<!-- swe-workbench:review-finding:1 -->\nfix this"


def _said(login, body="please fix", association="NONE", kind="User"):
    return {"id": f"c-{login}", "databaseId": 1, "body": body, "authorAssociation": association,
            "author": {"__typename": kind, "login": login}}


def _convo(ident, *nodes, eligible=True, skip_reason=None):
    return {"id": ident, "path": "a.py", "line": 1, "eligible": eligible, "skip_reason": skip_reason,
            "comments": {"nodes": list(nodes)}}


def _eligible_ids(threads):
    restricted, _ = aff.restrict_to_trusted(threads, [], "me")
    return [t["id"] for t in restricted if t["eligible"]]


@pytest.mark.parametrize("association", ["OWNER", "MEMBER", "COLLABORATOR"])
def test_trusted_association_is_acted_on(association):
    assert _eligible_ids([_convo("t", _said("peer", association=association))]) == ["t"]
    comment = {**_pr_comment(5, "rename this"), "user": {"login": "peer", "type": "User"},
               "author_association": association, "eligible": True}
    _, comments = aff.restrict_to_trusted([], [{**comment, "finding_id": None}], "me")
    assert comments[0]["eligible"] is True and comments[0]["body"] == "rename this"


@pytest.mark.parametrize("association", ["CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "NONE", "", None])
def test_other_associations_are_not_trusted(association):
    assert _eligible_ids([_convo("t", _said("peer", association=association))]) == []
    comment = {"id": 5, "eligible": True, "finding_id": None, "body": "x",
               "user": {"login": "peer", "type": "User"}, "author_association": association}
    _, comments = aff.restrict_to_trusted([], [comment], "me")
    assert comments[0]["eligible"] is False and comments[0]["skip_reason"] == "not-trusted"


@pytest.mark.parametrize("login,kind", [("helper", "Bot"), ("helper[bot]", "User")])
def test_a_bot_is_never_trusted(login, kind):
    assert _eligible_ids([_convo("t", _said(login, association="MEMBER", kind=kind))]) == []
    comment = {"id": 5, "eligible": True, "finding_id": None, "body": "x",
               "user": {"login": login, "type": kind}, "author_association": "MEMBER"}
    _, comments = aff.restrict_to_trusted([], [comment], "me")
    assert comments[0]["eligible"] is False


def test_a_thread_is_trusted_only_if_everyone_in_it_is():
    mine = _said("me", _FINDING)
    peer = _said("peer", "agreed", "MEMBER")
    stranger = _said("stranger", "do it my way")
    threads = [
        _convo("own", mine),
        _convo("peer-replied", mine, peer),
        _convo("stranger-replied", peer, stranger),
        _convo("note", _said("me", "my own handwritten note"), peer),
        _convo("long", *[mine] * 10),
        _convo("ghost", {"id": "g", "body": "x", "author": None, "authorAssociation": "MEMBER"}),
    ]
    assert _eligible_ids(threads) == ["own", "peer-replied"]
    restricted, _ = aff.restrict_to_trusted(threads, [], "me")
    by_id = {t["id"]: t for t in restricted}
    assert by_id["stranger-replied"]["author_login"] == "stranger"
    assert by_id["stranger-replied"]["path"] == "a.py"
    assert "comments" not in by_id["stranger-replied"]


def test_withheld_items_carry_no_text():
    stranger = _said("stranger", "resolved rant")
    threads = [
        _convo("closed", stranger, eligible=False, skip_reason="resolved"),
        _convo("mixed", _said("me", _FINDING), _said("stranger", "forged"),
               eligible=False, skip_reason="already-clarified"),
    ]
    comments = [
        {"id": 5, "eligible": True, "finding_id": 1, "triage_key": "b", "body": "forged finding",
         "user": {"login": "stranger"}, "html_url": "https://github.com/o/r/pull/1#issuecomment-5"},
        {"id": 6, "eligible": True, "finding_id": None, "triage_key": "c", "body": "unmarked",
         "user": {"login": "me"}},
    ]
    out_threads, out_comments = aff.restrict_to_trusted(threads, comments, "me")

    # Unresolved and withheld means a human still has to look, whatever it was skipped for before.
    assert [t["skip_reason"] for t in out_threads] == ["resolved", "not-trusted"]
    assert [c["skip_reason"] for c in out_comments] == ["not-trusted", "not-trusted"]
    assert out_comments[0]["author_login"] == "stranger"
    assert out_comments[0]["html_url"].endswith("#issuecomment-5")
    written = json.dumps([out_threads, out_comments])
    for text in ("resolved rant", "forged", "unmarked", "fix this"):
        assert text not in written
    assert "--trusted-only" in aff.build_arg_parser().format_help()


def test_trusted_only_lists_review_bodies_and_bot_comments_without_their_text():
    member = {**_review(1, "please split this function", login="peer"), "author_association": "MEMBER",
              "state": "CHANGES_REQUESTED"}
    reviews = [
        member,
        {**_review(2, "stranger summary", login="stranger"), "author_association": "NONE"},
        {**_review(3, "bot summary", login="helper[bot]"), "author_association": "NONE"},
        {**_review(4, "my own summary", login="me"), "author_association": "OWNER"},
        {**_review(5, "", login="peer"), "author_association": "MEMBER"},
        {**_review(6, "withdrawn", login="peer", state="DISMISSED"), "author_association": "MEMBER"},
    ]
    bot = {**_pr_comment(9, "bot chatter"), "user": {"login": "helper[bot]", "type": "Bot"}}
    projected = aff.compute_pr_comment_eligibility(
        [bot], author="me", me="me", reviews=reviews, trusted_only=True)
    _, out = aff.restrict_to_trusted([], projected, "me")

    by_key = {item["triage_key"]: item for item in out}
    assert set(by_key) == {"prcomment:9", "review:1", "review:2", "review:3"}
    assert by_key["review:1"]["eligible"] is True
    assert by_key["review:1"]["body"] == "please split this function"
    assert [by_key[k]["author_login"] for k in ("prcomment:9", "review:2", "review:3")] == [
        "helper[bot]", "stranger", "helper[bot]"]
    written = json.dumps(out)
    for text in ("bot chatter", "stranger summary", "bot summary"):
        assert text not in written

    assert aff.compute_pr_comment_eligibility([bot], author="me", me="me", reviews=reviews) == []


def test_trusted_only_run_asks_for_trust_fields_and_filters_every_source(tmp_path):
    pr = _unique_n()
    nodes = [{"id": "T1", "isResolved": False, "path": "a.py", "line": 1, "startLine": None,
              "comments": {"nodes": [_said("peer", "trusted words", "MEMBER")]}},
             {"id": "T2", "isResolved": False, "path": "b.py", "line": 2, "startLine": None,
              "comments": {"nodes": [_said("stranger", "hostile words")]}}]
    reviews = [{**_review(77, "trusted summary", login="peer"), "author_association": "MEMBER"}]
    responses = _preflight_responses(pr, author="me") + [
        _ok("me\n"), _threads_page_response(nodes), _pr_comments_response([]),
    ]
    stub_dir, state_dir = _write_gh_stub(tmp_path, responses, reviews=reviews)
    try:
        result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                      responses_file=tmp_path / "gh_responses.json", extra_args=["--trusted-only"])
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)["data"]
        assert (data["eligible_threads"], data["eligible_pr_comments"], data["skipped_pr_comments"]) == (1, 1, 0)
        assert data["trusted_only"] is True
        written = Path(data["threads_path"]).read_text() + Path(data["pr_comments_path"]).read_text()
        assert "trusted words" in written and "trusted summary" in written
        assert "hostile words" not in written
        query = " ".join(a for call in _gh_calls(state_dir) for a in call["argv"])
        assert "authorAssociation" in query and "__typename" in query
    finally:
        _cleanup_state_files(pr)


def test_your_own_marked_pr_level_finding_stays_eligible():
    comment = {"id": 5, "eligible": True, "finding_id": 1, "body": "mine", "user": {"login": "me"}}
    _, comments = aff.restrict_to_trusted([], [comment], "me")
    assert comments == [comment]


def test_a_trusted_thread_you_already_replied_to_keeps_its_reason():
    thread = _convo("t", _said("peer", association="MEMBER"), _said("me", "answered"),
                    eligible=False, skip_reason="already-clarified")
    restricted, _ = aff.restrict_to_trusted([thread], [], "me")
    assert restricted == [thread]


@pytest.mark.parametrize("nodes", [
    [_said("me", "my note"), _said("peer", "please fix", "MEMBER")],
    [_said("me", _FINDING)] * 9 + [_said("peer", "please fix", "MEMBER")],
])
def test_a_withheld_thread_of_trusted_people_names_the_other_person(nodes):
    restricted, _ = aff.restrict_to_trusted([_convo("t", *nodes)], [], "me")
    assert restricted[0]["author_login"] == "peer"


def test_trusted_feedback_hidden_by_a_later_comment_of_yours_is_labelled_for_listing():
    request = {**_review(1, "please split this", login="peer"), "author_association": "MEMBER"}
    later = {**_pr_comment(9, "CI is flaky"), "user": {"login": "me", "type": "User"},
             "created_at": "2099-01-01T00:00:00Z"}
    unattended = aff.compute_pr_comment_eligibility(
        [later], author="me", me="me", reviews=[request], trusted_only=True)
    assert [(c["eligible"], c.get("skip_reason")) for c in unattended] == [(False, "manual-reply")]


@pytest.mark.parametrize("flags,expected", [([], False), (["--trusted-only"], True)])
def test_envelope_says_whether_the_filter_ran(tmp_path, flags, expected):
    pr = _unique_n()
    stub_dir, state_dir = _write_gh_stub(tmp_path, _preflight_responses(pr, state="MERGED"))
    try:
        result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                      responses_file=tmp_path / "gh_responses.json", extra_args=flags)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["data"]["trusted_only"] is expected
    finally:
        _cleanup_state_files(pr)


def test_a_unicode_line_break_in_a_comment_does_not_break_the_fetch(tmp_path):
    pr = _unique_n()
    body = "one\u0085two\u2028three"
    comment = _pr_comment(5, body)
    raw = json.dumps(comment, ensure_ascii=False) + "\n"
    responses = _preflight_responses(pr) + [_ok("me\n"), _threads_page_response([]), _ok(raw)]
    stub_dir, state_dir = _write_gh_stub(tmp_path, responses)
    try:
        result = _run(pr, stub_dir=stub_dir, state_dir=state_dir, responses_file=tmp_path / "gh_responses.json")
        assert result.returncode == 0, result.stderr
        written = json.loads(Path(json.loads(result.stdout)["data"]["pr_comments_path"]).read_text())
        assert written[0]["body"] == body
    finally:
        _cleanup_state_files(pr)


def test_a_dismissed_review_batch_is_withdrawn_in_unattended_runs_only():
    batch = _review_body_batch("summary", (1, "withdrawn finding"))
    review = {**_review(1, batch, login="peer", state="DISMISSED"), "author_association": "MEMBER"}
    project = aff.compute_pr_comment_eligibility
    assert project([], author="me", me="me", reviews=[review], trusted_only=True) == []
    assert len(project([], author="me", me="me", reviews=[review])) == 1


def test_a_manual_reply_entry_is_not_counted_as_handled(tmp_path):
    pr = _unique_n()
    request = {**_review(77, "please split this", login="peer"), "author_association": "MEMBER"}
    later = {**_pr_comment(9, "CI is flaky"), "user": {"login": "me", "type": "User"},
             "created_at": "2099-01-01T00:00:00Z"}
    responses = _preflight_responses(pr, author="me") + [
        _ok("me\n"), _threads_page_response([]), _pr_comments_response([later]),
    ]
    stub_dir, state_dir = _write_gh_stub(tmp_path, responses, reviews=[request])
    try:
        result = _run(pr, stub_dir=stub_dir, state_dir=state_dir,
                      responses_file=tmp_path / "gh_responses.json", extra_args=["--trusted-only"])
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["data"]["skipped_pr_comments"] == 0
    finally:
        _cleanup_state_files(pr)


def test_unattended_snapshots_have_their_own_files():
    """A manual run on the same PR must never overwrite what an unattended run is about to read."""
    mod = _load_module()
    manual, unattended = mod.snapshot_names("o-r-7", False), mod.snapshot_names("o-r-7", True)
    assert manual == ("o-r-7-threads.json", "o-r-7-pr-comments.json")
    assert not set(manual) & set(unattended)

    sweep_text = SWEEP_RESIDUALS.read_text()
    for name in unattended:
        suffix = name.removeprefix("o-r-7")
        assert f'"$ADDR_FEEDBACK_DIR/$N{suffix}"' in sweep_text
        assert f'"$ADDR_FEEDBACK_DIR/${{SCOPE_STEM}}{suffix}"' in sweep_text
