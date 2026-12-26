# Unattended triage (`TRIAGE_MODE=auto`)

Set only by the peer review loop. Everything in `SKILL.md` applies except what is listed here.

## Guards

- Refuse auto mode unless `$CURRENT_USER` equals `$AUTHOR_LOGIN`.
- In Phase 1, pass `--own-findings-only` to `swe-workbench-address-feedback-fetch`. It keeps only
  threads and PR items you wrote that carry the review marker and that nobody else replied to, and
  withholds everyone else's text. Entries with `skip_reason` `not-own` always wait for a human: do
  not read them elsewhere, reply to them or resolve them. List them at the end, and also before the
  early "nothing to triage" exit, so feedback from others is never reported as none.
- In Phase 2, stop before editing and report it if `acquire` reports `dirty` or `diverged`, or
  unless the reviewed head SHA the caller passed, the fetch's `.data.head_sha` and
  `git -C "$WT" rev-parse HEAD` are all the same. A moved pull request needs a fresh review, and a
  branch that is only ahead carries unpushed commits that no one reviewed.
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

The caller also hands you the current review's findings. One that matches none of your eligible
threads has no thread of its own: it was skipped as unchanged, or folded into another reviewer's.
Triage it from the code alone, without reading, replying to or resolving anyone else's thread. When
the caller passed you a finding, do not take the early "nothing to triage" exit.

## Phase 4: verify before publishing

After the fixes, run the target repository's full test suite and its lint steps. Take both from its
CI workflows or contributor docs. Fall back to `swe-workbench:workflow-development`'s language
detection only when neither names any: a linter the repository never runs can fail on code this pass
did not touch and block every fix. If anything fails, stop: no commit and no push.
If no finding needed an edit, skip the commit and say so.

Once this pass has edited files, every stop until they are committed (a failed test, lint or
failed commit, or any other error) keeps them: report the path `$WT`, then unset `WT` before
running Phase 7, so the worktree survives. Phase 7 still reaps the scratch and state files.

Only then `git add` the files this pass edited, nothing else, and invoke
`swe-workbench:workflow-commit-and-pr` with "commit this", then "push this". Neither previews.
Between the two, `git -C "$WT" rev-list --count <head_sha>..HEAD` must print `1`, with `<head_sha>`
the fetch's `.data.head_sha`. Otherwise do not push; stop and report it.

## Phase 5 onward

Reply and resolve as usual. If any reply or resolve fails, run Phase 7, stop and report it. Skip the re-check
prompt and Phase 6 (it needs a preview confirmation), then run Phase 7.

Return to the caller: each finding with its disposition and commit, what still waits for a
human, and whether a stop condition was hit (failing tests, no edits, failed resolve).
