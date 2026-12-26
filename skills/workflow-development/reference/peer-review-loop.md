# Peer review loop (end of Phase 5)

A peer who knows only the pull request reviews it, and the findings are fixed.

## When it runs

Only when this Phase 5 run created the pull request and you are its author. It does not run for
extend, redesign, hotfix, converge or address-feedback, which also keeps it from calling itself.
When it runs, it replaces the "run `/swe-workbench:review`?" prompt.

## Rounds

At most three reviews. Keep the round number and the ledger in the workflow state file
(`context.peer_review`), so compaction cannot reset the cap. For each round:

1. Invoke `swe-workbench:workflow-pr-review` with `REVIEWER_AGENT=peer-reviewer`, `MODE=first-pass`
   in round one and `MODE=followup` after. Pass it the PR number and nothing about the work.
   Stop if the review aborts or posting fails (`status: partial`). A `skipped_reason` of
   `unchanged` is not a failure: the findings are already on the pull request.
2. Check each finding in the review's own output, posted or not, against the ledger by path and
   concern, however it is worded. A repeat of a
   CLARIFIED finding keeps that disposition. A repeat of an ADDRESSED one is still open.
3. Stop if nothing but CLARIFIED repeats is Medium or above.
4. Stop if this was the third review. The cap is checked here, before fixing, so no fix ships
   unreviewed.
5. Invoke `swe-workbench:workflow-address-feedback` with `TRIAGE_MODE=auto` and the ledger. A
   repeat of an ADDRESSED finding may have no new thread, so hand it over with its path and
   concern. Then record each finding's path, concern, disposition and commit in the ledger.
6. Stop if tests failed, the pass made no edits, or a reply or resolve failed.

Ask the user only when the code cannot settle a finding.

## Report

State why the loop stopped, the rounds run, what was fixed and in which commits, and every
finding still open, Low ones included.
