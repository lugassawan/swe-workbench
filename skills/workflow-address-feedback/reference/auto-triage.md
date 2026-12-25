# Unattended triage (`TRIAGE_MODE=auto`)

Set only by the peer review loop. Everything in `SKILL.md` applies except what is listed here.

## Guards

- Refuse auto mode unless `$CURRENT_USER` equals `$AUTHOR_LOGIN`.
- In Phase 1, pass `--own-findings-only` to `swe-workbench-address-feedback-fetch`. It keeps only
  threads and PR items you wrote that carry the review marker and that nobody else replied to, and
  withholds everyone else's text. Entries with `skip_reason` `not-own` always wait for a human: do
  not read them elsewhere, reply to them or resolve them. List them at the end, and also before the
  early "nothing to triage" exit, so feedback from others is never reported as none.
- In Phase 2, if `acquire` reports `dirty` or `diverged`, stop before editing and report it.
- Handle Medium and above. Leave Low findings open and list them.

## Per finding (replaces the Phase 3 prompts, the Phase 4 fix question and the reply questions)

Do not offer to resume saved triage, and ask for no fix approach or reply text: write both
yourself. The caller passes its ledger of earlier findings. A repeat of a CLARIFIED one, however
reworded, gets a reply citing that decision and is resolved without an edit. A repeat of an
ADDRESSED one means the fix did not hold: treat it as new. Otherwise read the code the finding
names, then decide:

- **ADDRESSED**: the code shows the problem. Fix it; check a suggested fix before applying it.
- **CLARIFIED**: the code shows the finding is wrong. The reply quotes the evidence.
- **Ask**: the code cannot settle it, for example a product decision. Ask the owner that one
  question, then continue.

## Phase 4: verify before publishing

After the fixes, run the target repository's full test suite and its lint step, found the way
`swe-workbench:workflow-development` detects them. If anything fails, stop: no commit and no push,
run Phase 7 and report the failure. If no finding needed an edit, skip the commit and say so.

Only then `git add` the files this pass edited, nothing else, and invoke
`swe-workbench:workflow-commit-and-pr` with "commit this", then "push this". Neither previews.

## Phase 5 onward

Reply and resolve as usual. If any reply or resolve fails, run Phase 7, stop and report it. Skip the re-check
prompt and Phase 6 (it needs a preview confirmation), then run Phase 7.

Return to the caller: each finding with its disposition and commit, what still waits for a
human, and whether a stop condition was hit (failing tests, no edits, failed resolve).
