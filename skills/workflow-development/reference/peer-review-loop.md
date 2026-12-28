# Peer review loop (end of Phase 5)

A peer who knows only the pull request reviews it. Its findings, and feedback from trusted people,
are fixed or answered.

## When it runs

Only when this Phase 5 run created the pull request and you are its author. It does not run for
extend, redesign, hotfix, converge or address-feedback, which also keeps it from calling itself.
When it runs, it replaces the "run `/swe-workbench:review`?" prompt.

## Rounds

At most three reviews. Keep the round number and the ledger in the workflow state file
(`context.peer_review`), so compaction cannot reset the cap. For each round:

1. Invoke `swe-workbench:workflow-pr-review` with `REVIEWER_AGENT=peer-reviewer`, `MODE=first-pass`
   in round one and `MODE=followup` after. Pass it the PR number and nothing about the work.
   Note the reviewed head SHA. Stop if the review aborts or posting fails (`status: partial`). A `skipped_reason` of
   `unchanged` is not a failure: the findings are already on the pull request.
2. Check each finding in the review's own output, posted or not, against the ledger by path and
   concern, however it is worded. A repeat of a
   CLARIFIED finding keeps that disposition. A repeat of an ADDRESSED one is still open.
3. Invoke `swe-workbench:workflow-address-feedback` with `TRIAGE_MODE=auto`, the ledger, the
   reviewed head SHA, and every finding of this review, Low included, each with its path and
   concern: some have no new thread of yours. Do this even when the review found nothing: the pass
   also picks up feedback from trusted people. Then record each item's path, concern, author,
   disposition and commit in the ledger.
4. Stop if tests or lint failed, or the pass hit any other stop: a failed commit or push, reply or
   resolve.
5. Stop if the pass fixed nothing Medium or above, or if this was the third review. A fix for
   someone else's feedback counts as Medium or above. The cap limits reviews, not fixes, so it is
   checked after fixing. No review has seen the commits of this last pass: mark them not
   re-reviewed in the ledger.

Ask the user only when the code cannot settle a finding, or feedback asks for more than this pull
request.

## Report

State why the loop stopped, the rounds run, and what was fixed and in which commits. Put fixes made
after the last review under their own "Fixed, not re-reviewed" heading. List every finding answered
without a change, with the reason, and every item still open, with what blocked it. For feedback
left to the owner, give its author and location.
