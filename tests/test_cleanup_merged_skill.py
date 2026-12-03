"""Regression tests for workflow-cleanup-merged and plan-workflow-section fixes.

Defects addressed:
1. cleanup-merged Step 3 must call ExitWorktree action=keep BEFORE cwd anchor and BEFORE
   git pull — the rimba post-merge hook fires during the pull, which can strand the session
   at $HOME if the session is still inside the worktree being deleted.
2. cleanup-merged rimba binary path must handle partial success (worktree gone, branch
   undeleted) by falling through to branch deletion (Step 6, after the #535 reorder that
   moved Residual Sweep to Step 5) rather than aborting.
3. plan-workflow-section Phase 1 must not present using-git-worktrees as a peer-primary
   path alongside rimba — it causes EnterWorktree to mangle branch names.
"""

import os
from pathlib import Path

ROOT = Path(__file__).parent.parent
SKILL = ROOT / "skills" / "workflow-cleanup-merged" / "SKILL.md"
TEMPLATE = ROOT / "skills" / "workflow-development" / "templates" / "plan-workflow-section.md"
SWEEP_SCRIPT = ROOT / "bin" / "swe-workbench-sweep-residuals"
WORKTREE_REMOVAL_STRATEGIES_REF = (
    ROOT / "skills" / "workflow-cleanup-merged" / "reference" / "worktree-removal-strategies.md"
)
LEASED_ANCHOR_CLEANUP_REF = (
    ROOT / "skills" / "workflow-cleanup-merged" / "reference" / "leased-anchor-cleanup.md"
)


def test_cleanup_merged_step3_calls_exit_worktree_before_cwd_anchor():
    """Step 3 must call ExitWorktree action=keep BEFORE MAIN_REPO derivation.

    The rimba post-merge hook fires during git pull in Step 3. If the session is still
    inside the worktree when pull runs, the hook deletes the cwd and rimba's subsequent
    git branch -D fires from a dead directory — leaving the branch alive and the session
    stranded at $HOME. ExitWorktree action=keep must precede MAIN_REPO derivation.
    """
    body = SKILL.read_text()
    assert "### Step 3" in body, "Step 3 section must exist"
    step3 = body.split("### Step 3")[1].split("### Step 4")[0]

    # Structural check: ExitWorktree must be in sub-section 3a (before 3b)
    assert "**3a." in step3, "Step 3 must have a **3a. sub-section"
    assert "**3b." in step3, "Step 3 must have a **3b. sub-section"
    section_3a = step3.split("**3b.")[0]
    assert "ExitWorktree" in section_3a, (
        "ExitWorktree must be in sub-section 3a (before **3b.), not a later section"
    )
    assert "action=keep" in section_3a, (
        "ExitWorktree action=keep must appear in sub-section 3a"
    )

    # Ordering check: MAIN_REPO= and git pull are in 3b/3c, after 3a
    section_3bc = step3.split("**3b.")[1]
    assert "MAIN_REPO=" in section_3bc, "MAIN_REPO= derivation must be in 3b or later"
    assert "git pull" in section_3bc, "git pull must be in 3b or later (after ExitWorktree)"


def test_cleanup_merged_step3_exit_worktree_is_no_op_when_not_entered():
    """Step 3 ExitWorktree instruction must explicitly note it is a no-op when
    EnterWorktree was never called, so agents don't abort when the tool is absent."""
    body = SKILL.read_text()
    step3 = body.split("### Step 3")[1].split("### Step 4")[0]

    assert "no-op" in step3.lower() or "not entered" in step3.lower() or "never called" in step3.lower(), (
        "Step 3 must clarify that ExitWorktree is a no-op when the session did not "
        "enter via EnterWorktree — agents must not abort if the tool is unavailable"
    )


def test_cleanup_merged_rimba_path_handles_partial_success():
    """rimba binary path must recover from 'worktree gone but branch undeleted'.

    When rimba's child process inherits a dead cwd (the worktree directory was already
    removed by the hook fast path), rimba remove can succeed at deleting the worktree
    directory but fail at git branch -D because the subprocess cwd is gone. The skill
    must treat this as partial success and fall through to Step 6 (Delete Branches,
    after the #535 reorder moved Residual Sweep to Step 5) for branch cleanup.
    """
    body = WORKTREE_REMOVAL_STRATEGIES_REF.read_text()
    assert "## rimba (MCP / binary)" in body, "rimba strategy section must exist"
    assert "## shell fallback" in body, "shell fallback section must exist as boundary"
    rimba_block = body.split("## rimba (MCP / binary)")[1].split("## shell fallback")[0]

    has_partial = "partial" in rimba_block.lower()
    has_fallthrough = "fall through to Step 6" in rimba_block or "fall through to step 6" in rimba_block.lower()

    assert has_partial and has_fallthrough, (
        "rimba strategy Failure handling must mention both 'partial' (success) "
        "and 'fall through to Step 6' — both phrases are required to catch "
        "regressions where only one phrase is present but not the other"
    )


def test_cleanup_merged_common_mistakes_covers_exit_worktree():
    """Common Mistakes table must warn about skipping ExitWorktree before rimba."""
    body = SKILL.read_text()
    assert "## Common Mistakes" in body, "Common Mistakes section must exist"
    mistakes = body.split("## Common Mistakes")[1]

    assert "ExitWorktree" in mistakes, (
        "Common Mistakes must include a row about skipping ExitWorktree action=keep "
        "before rimba removal in a session entered via EnterWorktree"
    )


def test_phase1_template_rimba_is_primary_not_peer():
    """Phase 1 template must present rimba as the primary path.

    The plan-workflow-section template must not list using-git-worktrees as a peer-primary
    path alongside rimba add. When agents see them as peers, they invoke
    superpowers:using-git-worktrees, whose Step 1a steers toward EnterWorktree name=…
    which mangles slash-containing branch names (e.g. feature/101-foo becomes
    worktree-feature+101-foo).
    """
    body = TEMPLATE.read_text()

    # Phase 1 content: between "Phase 1" and "Phase 2"
    assert "### Phase 1" in body, "Template must contain ### Phase 1 section"
    phase1 = body.split("### Phase 1")[1]
    if "### Phase 2" in phase1:
        phase1 = phase1.split("### Phase 2")[0]

    assert "rimba" in phase1, "Phase 1 must mention rimba as the branch creation tool"

    rimba_idx = phase1.find("rimba")
    superp_idx = phase1.find("using-git-worktrees")

    # using-git-worktrees must either be absent from Phase 1, or appear AFTER rimba
    # and only in a fallback/conditional context
    if superp_idx != -1:
        assert rimba_idx < superp_idx, (
            "rimba must appear before using-git-worktrees in Phase 1 "
            f"(rimba at {rimba_idx}, using-git-worktrees at {superp_idx})"
        )
        # Verify using-git-worktrees is framed as a fallback (not a peer primary)
        context_around = phase1[max(0, superp_idx - 80):superp_idx + 80].lower()
        fallback_keywords = ["fallback", "else", "absent", "without", "only when", "not found", "unavailable"]
        assert any(kw in context_around for kw in fallback_keywords), (
            "using-git-worktrees in Phase 1 must be framed as a fallback "
            "(preceded by a conditional like 'else', 'fallback', 'absent', etc.), "
            f"not as a peer primary option. Context: '{context_around}'"
        )


def test_cleanup_merged_documents_hook_interrupted_recovery():
    """SKILL.md must document the HOOK_INTERRUPTED signal and its recovery (issue #496).

    sync-and-verify.sh now emits a second stdout field, HOOK_INTERRUPTED=0|1, detecting
    a registered worktree whose directory is missing on disk (a timeout or external kill
    landed mid-rm inside the rimba post-merge hook). The skill must document the signal,
    the Failure Mode Table row, and the manual `git worktree prune` recovery — the script
    is verify-only and never auto-remediates.
    """
    body = SKILL.read_text()

    assert "HOOK_INTERRUPTED" in body, (
        "SKILL.md must mention the HOOK_INTERRUPTED stdout field"
    )

    assert "## Failure Mode Table" in body, "Failure Mode Table section must exist"
    failure_table = body.split("## Failure Mode Table")[1].split("## Common Mistakes")[0]

    assert "HOOK_INTERRUPTED=1" in failure_table, (
        "Failure Mode Table must have a row keyed on HOOK_INTERRUPTED=1"
    )
    assert "git worktree prune" in failure_table, (
        "Failure Mode Table's partial-deletion row must name the recovery command "
        "git worktree prune"
    )


def test_cleanup_merged_step6_delegates_to_delete_branches_script():
    """Step 6 must delegate branch deletion to delete-branches.sh via eval.

    The inline git branch -D / git push origin --delete commands were extracted
    into delete-branches.sh (issue #449). Branch deletion was renumbered from
    Step 5 to Step 6 by the #535 reorder (Residual Sweep now runs first, as Step 5,
    so a stale address-feedback-<N> worktree holding the PR's real head branch
    checked out is cleared before this step's git branch -D runs). The skill slice
    for Step 6 must reference the script and document both KEY=VALUE outputs; the
    old inline commands must not appear within the Step 6 slice (they may still
    appear in prose tables elsewhere, so the check is slice-scoped).
    """
    body = SKILL.read_text()

    assert "### Step 6 — Delete Branches" in body, (
        "Step 6 heading must be '### Step 6 — Delete Branches'"
    )
    assert "### Step 7 — Report" in body, (
        "The Report step must stay at Step 7"
    )

    step6_slice = body.split("### Step 6 — Delete Branches")[1].split("### Step 7")[0]

    assert "delete-branches.sh" in step6_slice, (
        "Step 6 slice must reference delete-branches.sh"
    )
    assert "LOCAL_DELETED" in step6_slice, (
        "Step 6 slice must document LOCAL_DELETED output"
    )
    assert "REMOTE_DELETED" in step6_slice, (
        "Step 6 slice must document REMOTE_DELETED output"
    )

    # The old inline commands must not appear within Step 6 (they were extracted)
    assert "git branch -D <headRefName>" not in step6_slice, (
        "git branch -D <headRefName> must not appear inline in Step 6 — "
        "it was extracted into delete-branches.sh"
    )
    assert "git push origin --delete <headRefName>" not in step6_slice, (
        "git push origin --delete <headRefName> must not appear inline in Step 6 — "
        "it was extracted into delete-branches.sh"
    )


# ---------------------------------------------------------------------------
# No-op ambiguity reframe (#497)
# ---------------------------------------------------------------------------

def test_step3_no_longer_claims_no_op_confirms_cd_entry():
    """Step 3a must not assert an ExitWorktree no-op as definitive proof of cd-entry.

    A no-op means only "no active EnterWorktree session" — caused by either
    cd-fallback entry OR compaction dropping harness-level tracking (#497). The
    two are indistinguishable from ExitWorktree's output alone.
    """
    body = SKILL.read_text()
    assert "confirming cd-entry" not in body, (
        "SKILL.md must not claim an ExitWorktree no-op confirms cd-entry with "
        "certainty — compaction-dropped tracking presents identically."
    )


def test_step3_names_compaction_as_alternative_cause():
    body = SKILL.read_text()
    step3 = body.split("### Step 3")[1].split("### Step 4")[0]
    assert "compaction" in step3.lower(), (
        "Step 3 must name compaction as an alternative cause of an ExitWorktree no-op."
    )


def test_common_mistakes_no_op_row_reframed():
    """The Common Mistakes row about cd-fallback ExitWorktree must not assert
    cd-entry with certainty either — same reframe as Step 3."""
    body = SKILL.read_text()
    assert "## Common Mistakes" in body, "Common Mistakes section must exist"
    mistakes = body.split("## Common Mistakes")[1]
    assert "confirming cd-entry" not in mistakes and "confirms cd-entry" not in mistakes, (
        "Common Mistakes table must not assert an ExitWorktree no-op confirms "
        "cd-entry with certainty."
    )
    assert "compaction" in mistakes.lower(), (
        "Common Mistakes table must name compaction as an alternative cause "
        "wherever it discusses the ExitWorktree no-op."
    )


# ---------------------------------------------------------------------------
# Step 5 — Residual Sweep (issue #535)
# ---------------------------------------------------------------------------

def test_cleanup_merged_step5_delegates_to_sweep_residuals_script():
    """Step 5 must delegate residual reaping to swe-workbench-sweep-residuals, piped
    through the standard envelope checker (no eval — the envelope migration retired
    the KEY=VALUE/eval contract every other companion script in this file still uses).
    """
    body = SKILL.read_text()

    assert "### Step 5 — Residual Sweep" in body, (
        "Step 5 heading must be '### Step 5 — Residual Sweep (PR-scoped)'"
    )
    assert "### Step 6 — Delete Branches" in body, (
        "Step 6 heading must exist immediately after Step 5"
    )

    step5_slice = body.split("### Step 5 — Residual Sweep")[1].split("### Step 6 — Delete Branches")[0]

    assert "swe-workbench-sweep-residuals" in step5_slice, (
        "Step 5 slice must reference swe-workbench-sweep-residuals"
    )
    assert "swe-workbench-result-check" in step5_slice, (
        "Step 5 slice must pipe swe-workbench-sweep-residuals' output through "
        "swe-workbench-result-check, validating the envelope before use"
    )
    assert "eval" not in step5_slice, (
        "Step 5 slice must not use eval — the envelope contract replaced the old "
        "KEY=VALUE/eval pattern"
    )


def test_cleanup_merged_step5_precedes_step6_delete_branches():
    """Residual Sweep (Step 5) must run BEFORE Delete Branches (Step 6).

    Found in PR #539 review: an address-feedback-<N> worktree checks out the PR's
    real head branch directly. If a stale one survives an interrupted flow and
    branch deletion ran first, git would refuse the `git branch -D` and `eval`
    would swallow the failure silently, leaving Step 5 (which would free the
    branch by removing the stale worktree) never reached. The sweep must run
    first so this race cannot occur.
    """
    body = SKILL.read_text()
    step5_idx = body.index("### Step 5 — Residual Sweep")
    step6_idx = body.index("### Step 6 — Delete Branches")
    assert step5_idx < step6_idx, (
        "Step 5 (Residual Sweep) must appear before Step 6 (Delete Branches) — "
        "the sweep must clear a stale address-feedback worktree's branch lock "
        "before delete-branches.sh attempts to force-delete the PR's head branch"
    )


def test_cleanup_merged_step5_documents_dirty_worktree_skip():
    """Step 5's prose must document that dirty worktrees are skipped, not force-removed.

    Found in PR #539 review: reap_one_worktree force-removed worktrees/branches
    with no uncommitted-changes check, risking silent data loss on exactly the
    interrupted-flow worktrees this backstop targets.
    """
    body = SKILL.read_text()
    step5_slice = body.split("### Step 5 — Residual Sweep")[1].split("### Step 6 — Delete Branches")[0]
    assert "uncommitted" in step5_slice.lower(), (
        "Step 5 prose must document that worktrees with uncommitted changes are "
        "skipped rather than force-removed"
    )


def test_sweep_residuals_script_exists_and_is_executable():
    """SKILL.md's Step 6 reference target must actually exist and be runnable."""
    assert SWEEP_SCRIPT.is_file(), f"{SWEEP_SCRIPT} must exist"
    assert os.access(SWEEP_SCRIPT, os.X_OK), f"{SWEEP_SCRIPT} must be executable"


def test_sweep_residuals_script_never_touches_shared_parent_dirs():
    """swe-workbench-sweep-residuals must never rmdir or bare-rm-rf the shared containing dirs.

    /tmp/swe-workbench-pr-review/ and /tmp/swe-workbench-address-feedback/ are
    shared across concurrent PRs — a concurrent unrelated PR may hold live state
    there. The script must only ever touch PR-#N-keyed files/dirs beneath them,
    routed through the two runtime guard scripts rather than bare rm.
    """
    src = SWEEP_SCRIPT.read_text()

    assert "rmdir" not in src, (
        "swe-workbench-sweep-residuals must never call rmdir — it could remove a shared "
        "parent dir out from under a concurrent PR"
    )
    assert 'rm -rf "/tmp/swe-workbench-pr-review"' not in src, (
        "swe-workbench-sweep-residuals must never bare-rm-rf the shared pr-review parent dir"
    )
    assert 'rm -rf "/tmp/swe-workbench-address-feedback"' not in src, (
        "swe-workbench-sweep-residuals must never bare-rm-rf the shared address-feedback parent dir"
    )
    assert "swe-workbench-clean-ephemeral" in src, (
        "swe-workbench-sweep-residuals must route worktree removal through bin/swe-workbench-clean-ephemeral"
    )
    assert "swe-workbench-clean-state-files" in src, (
        "swe-workbench-sweep-residuals must route state-file removal through bin/swe-workbench-clean-state-files"
    )


def test_sweep_residuals_script_never_force_deletes_address_feedback_branch():
    """swe-workbench-sweep-residuals must never git branch -D an address-feedback-N branch.

    That branch may be the PR's real head branch — only its worktree is safe to
    remove, never the branch itself.
    """
    src = SWEEP_SCRIPT.read_text()
    assert 'git branch -D "address-feedback' not in src, (
        "swe-workbench-sweep-residuals must never force-delete an address-feedback-N branch — "
        "it may be the PR's real head branch"
    )


def test_cleanup_merged_step7_report_includes_sweep_line():
    """Step 7's report block must document the residual sweep result."""
    body = SKILL.read_text()
    assert "### Step 7 — Report" in body, "Step 7 — Report heading must exist"
    step7_slice = body.split("### Step 7 — Report")[1].split("## Worktree Removal Strategies")[0]

    assert "SWEPT_WORKTREES" in step7_slice or "Residual sweep" in step7_slice, (
        "Step 7's report block must include a line documenting the residual "
        "sweep result (SWEPT_WORKTREES/SWEPT_STATE_FILES or 'Residual sweep' wording)"
    )


def test_cleanup_merged_step7_report_includes_session_residuals_line():
    """Step 7's report block must also document the session-residual sweep result
    (SWEPT_SESSION_FILES/SWEPT_RUN_DIRS) — issue #595, PR #597 review feedback.

    A prior version of this file only had test_cleanup_merged_step7_report_includes_sweep_line,
    whose assertion is already satisfied by pre-existing text (SWEPT_WORKTREES/'Residual sweep'),
    so it silently passed regardless of whether this newer line was present, garbled, or dropped.
    """
    body = SKILL.read_text()
    step7_slice = body.split("### Step 7 — Report")[1].split("## Worktree Removal Strategies")[0]

    assert "Session residuals" in step7_slice, (
        "Step 7's report block must include a 'Session residuals' line"
    )
    assert "swept_session_files" in step7_slice, (
        "Step 7's report block must reference .data.swept_session_files"
    )
    assert "swept_run_dirs" in step7_slice, (
        "Step 7's report block must reference .data.swept_run_dirs"
    )


def test_cleanup_merged_step7_report_includes_retained_and_failed_line():
    """Step 7's report block must document retained/failed residuals so a
    deliberately-preserved dirty worktree, or an artifact whose removal was
    attempted but failed, is reported rather than silently dropped from the
    tally (this is the ticket's headline correction — see
    test_dirty_pr_review_worktree_skipped_not_removed in test_sweep_residuals.py).
    """
    body = SKILL.read_text()
    step7_slice = body.split("### Step 7 — Report")[1].split("## Worktree Removal Strategies")[0]

    assert "retained_worktrees" in step7_slice, (
        "Step 7's report block must reference .data.retained_worktrees"
    )
    assert "failed_removals" in step7_slice, (
        "Step 7's report block must reference .data.failed_removals"
    )


def test_cleanup_merged_reports_retained_legacy_artifacts():
    """Unattributable review artifacts must be visible in both sweep semantics and report."""
    body = SKILL.read_text()
    step5 = body.split("### Step 5 — Residual Sweep")[1].split(
        "### Step 6 — Delete Branches"
    )[0]
    step7 = body.split("### Step 7 — Report")[1].split(
        "## Worktree Removal Strategies"
    )[0]

    assert "retained_artifacts" in step5
    assert "legacy" in step5.lower() and "run dir" in step5.lower()
    assert "root" in step5.lower() and "diff" in step5.lower()
    assert "retained_artifacts" in step7
    assert "retained artifact" in step7.lower()
    assert "path" in step7.lower() and "reason" in step7.lower()

    failure_table = body.split("## Failure Mode Table")[1].split(
        "### Recovery Examples"
    )[0]
    assert "retained_state_files" in failure_table
    assert "retained_artifacts" in failure_table


def test_cleanup_merged_step5_scratchpad_sweep_is_session_scoped_not_pr_scoped():
    """Step 5's session-scratchpad sweep must be documented as scoped by session id,
    deliberately NOT scoped to #<number> — issue #595 / AC4: scratchpad residuals
    never carry a #<number> token, so PR-keyed name matching can never reach them.
    This replaced the old prose instruction telling the agent to hunt them down
    manually; the sweep is now shipped shell code.

    Prose intentionally avoids the "Block C"/"Block D" labels used in
    swe-workbench-sweep-residuals's own comments — Step 3 already uses "Block D" for an
    unrelated sync-and-verify.sh concept (hook-interruption detection), and
    reusing the letter in Step 5's prose would be ambiguous within the same file.
    """
    body = SKILL.read_text()
    step5_slice = body.split("### Step 5 — Residual Sweep")[1].split("### Step 6 — Delete Branches")[0]

    assert "run-dir sweep" in step5_slice, "Step 5 must document the run-dir sweep"
    assert "session-scratchpad sweep" in step5_slice, (
        "Step 5 must document the session-scratchpad sweep"
    )
    assert "not" in step5_slice and "#<number>" in step5_slice, (
        "Step 5 must explicitly note the session-scratchpad sweep is NOT scoped to #<number>"
    )
    assert "session id" in step5_slice or "CLAUDE_CODE_SESSION_ID" in step5_slice, (
        "Step 5 must explain the scratchpad sweep is scoped structurally by session id"
    )
    assert "silent no-op" not in step5_slice and "session_scratch_unresolved" in step5_slice, (
        "Step 5 must note that an unverified scratchpad warns instead of passing as clean"
    )


def test_cleanup_merged_report_prints_sweep_warnings_only_when_present() -> None:
    body = SKILL.read_text()
    step7 = body.split("### Step 7 — Report")[1].split("### Step 8")[0]
    failure_table = body.split("## Failure Mode Table")[1].split("### Recovery Examples")[0]

    assert "⚠ Warnings:" in step7
    assert "- <message>" in step7
    assert ".warnings[]" in step7
    assert "only when `.warnings` is non-empty" in " ".join(step7.split())
    assert "session_scratch_unresolved" in failure_table
    assert "session_scratch_incomplete" in failure_table

    leased_report = _leased_anchor_route().split("## Report")[1].split("## Failure and retry")[0]
    assert "⚠ Warnings:" in leased_report
    assert "- <message>" in leased_report
    assert "only when `.warnings` is non-empty" in leased_report


def test_session_scratch_cleanup_is_platform_neutral() -> None:
    text = SKILL.read_text()
    section = text[text.index("The session-scratchpad sweep"):text.index("The checker validates the envelope")]

    assert "session scratch adapter" in section
    assert "multiple active" in section
    assert "swept_session_files = 0" in section
    assert "CLAUDE_CODE_SESSION_ID" not in section
    assert "/tmp/claude-" not in section


def _leased_anchor_route() -> str:
    return LEASED_ANCHOR_CLEANUP_REF.read_text()


def test_foreign_primary_lease_is_detected_before_exit_worktree() -> None:
    skill = SKILL.read_text()
    step3 = skill.split("### Step 3")[1].split("### Step 4")[0]
    preflight = step3.split("**3a.")[0]

    assert "swe-workbench-handoff list | swe-workbench-result-check swb.handoff/1" in preflight
    assert "git worktree list --porcelain" in preflight
    assert "canonical" in preflight.lower()
    assert "foreign" in preflight.lower()
    assert "leased-anchor-cleanup.md" in skill


def test_foreign_lease_path_prepares_before_exit_and_executes_literal_request_after_exit() -> None:
    route = _leased_anchor_route()
    execute = (
        "swe-workbench-cleanup-merged execute --request "
        "123e4567-e89b-12d3-a456-426614174000 --as claude "
        "--session-ref-env CLAUDE_CODE_SESSION_ID "
        "| swe-workbench-result-check swb.cleanup-merged/1"
    )

    assert "printf '%s' \"$PREPARED\" | jq -r '.data.request_id'" in route
    assert route.index("swe-workbench-cleanup-merged prepare") < route.index("ExitWorktree(action=keep)")
    assert route.index("ExitWorktree(action=keep)") < route.index(execute)
    assert "$REQUEST_ID" not in route
    assert "$(" not in route[route.index("ExitWorktree(action=keep)"):]


def test_foreign_lease_path_skips_only_main_sync_and_never_runs_ordinary_bash_after_exit() -> None:
    route = _leased_anchor_route()
    after_exit = route.split("ExitWorktree(action=keep)", 1)[1]

    assert "main sync is intentionally skipped" in route
    assert "do not issue another Bash call" in route
    assert "git pull" not in after_exit
    assert "rimba clean --merged" not in after_exit


def test_foreign_lease_path_requires_no_helper_worktree_or_manual_fresh_session() -> None:
    route = _leased_anchor_route()

    assert "helper worktree" in route
    assert "manual fresh session" in route
    assert "git worktree add" not in route
    assert "EnterWorktree" not in route


def test_foreign_lease_path_reports_cleanup_counts_branches_and_sync_skip_reason() -> None:
    route = _leased_anchor_route()
    report = route.split("## Report")[1]

    for field in (
        "worktree_removed",
        "residual_none",
        "local_branch_deleted",
        "remote_branch_deleted",
        "main_sync_skipped",
    ):
        assert field in report
    assert "sync skipped — foreign primary lease" in report


def test_foreign_lease_path_resolves_deferred_follow_up_before_prepare() -> None:
    route = _leased_anchor_route()
    deferred = route.split("## Deferred-verification choice")[1].split("## Prepare")[0]

    assert "file_issue" in deferred
    assert "skip" in deferred
    assert "Create a test branch" not in deferred


def test_ordinary_unleased_cleanup_contract_is_preserved() -> None:
    skill = SKILL.read_text()
    ordinary = skill.split("**3a.")[1]

    assert len(skill.splitlines()) <= 300
    assert "git pull --ff-only origin \"$DEFAULT_BRANCH\"" in ordinary
    assert "### Step 4 — Remove Worktree" in skill
    assert "### Step 8 — Deferred-verification follow-up" in skill
    assert "leased-anchor-cleanup.md" in skill
