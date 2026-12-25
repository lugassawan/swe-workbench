# Unattended triage (`TRIAGE_MODE=auto`)

Set only by the peer review loop. Everything in `SKILL.md` applies except what is listed here.

## Guards

- Refuse auto mode unless `$CURRENT_USER` equals `$AUTHOR_LOGIN`.
- Handle only feedback you wrote that carries the review marker: a thread whose opening comment is
  yours and starts with `<!-- swe-workbench:review-finding:`, or a projected PR item with a
  `.finding_id` from your own batch. Everyone else's threads and comments always wait for a human:
  do not reply to or resolve them, and list them at the end.
- Handle Medium and above. Leave Low findings open and list them.

## Per finding (replaces the Phase 3 prompts)

Do not offer to resume saved triage. Read the code the finding names, then decide:

- **ADDRESSED**: the code shows the problem. Fix it; check a suggested fix before applying it.
- **CLARIFIED**: the code shows the finding is wrong. The reply quotes the evidence.
- **Ask**: the code cannot settle it, for example a product decision. Ask the owner that one
  question, then continue.

## Phase 4: verify before publishing

After the fixes, run the target repository's full test suite and its lint step, found the way
`swe-workbench:workflow-development` detects them. If anything fails, stop: no commit and no push,
and report the failure. If no finding needed an edit, skip the commit and say so.

Only then invoke `swe-workbench:workflow-commit-and-pr` to commit and push.

## Phase 5 onward

Reply and resolve as usual. If any reply or resolve fails, stop and report it. Skip the re-check
prompt and Phase 6 (it needs a preview confirmation), then run Phase 7.

Return to the caller: each finding with its disposition and commit, what still waits for a
human, and whether a stop condition was hit (failing tests, no edits, failed resolve).
