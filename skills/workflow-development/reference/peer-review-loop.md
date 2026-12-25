# Peer review loop (end of Phase 5)

A peer who knows only the pull request reviews it, and the findings are fixed.

## When it runs

Only when this Phase 5 run created the pull request and you are its author. It does not run for
extend, redesign, hotfix, converge or address-feedback, which also keeps it from calling itself.
When it runs, it replaces the "run `/swe-workbench:review`?" prompt.

## Rounds

At most three reviews. For each round:

1. Invoke `swe-workbench:workflow-pr-review` with `REVIEWER_AGENT=peer-reviewer`, `MODE=first-pass`
   in round one and `MODE=followup` after. Pass it the PR number and nothing about the work.
2. Check each finding against the ledger. A finding with the same path and concern as an earlier
   one, however reworded, keeps the earlier disposition and is not fixed again.
3. Stop if nothing new is Medium or above.
4. Stop if this was the third review. The cap is checked here, before fixing, so no fix ships
   unreviewed.
5. Invoke `swe-workbench:workflow-address-feedback` with `TRIAGE_MODE=auto`, and record each
   finding's path, concern, disposition and commit in the ledger.
6. Stop if tests failed, the pass made no edits, or a reply or resolve failed.

Ask the user only when the code cannot settle a finding.

## Report

State why the loop stopped, the rounds run, what was fixed and in which commits, and every
finding still open, Low ones included.
