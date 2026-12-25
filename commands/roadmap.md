---
description: Turn a goal into a phased roadmap, saved as a file or as a GitHub Project with milestones and issues
argument-hint: <goal> [--output file|github] [--grill | --standard]
---

<!-- swb-phase: plan -->

The user wants a roadmap for: $ARGUMENTS

If $ARGUMENTS contains a ticket reference, invoke `swe-workbench:ticket-context` first and prepend its structured summary to the delegation context below. Skip if $ARGUMENTS is free-text with no recognizable ref.

**Output flag.** `--output <value>` or `--output=<value>`, matched as a whole token. The value is `file` or `github`; remove the flag and its value from $ARGUMENTS. Any other value, a missing value or a repeated flag: print `unknown --output '<value>'; valid: file, github` and stop. Without the flag the destination is asked on every run and never remembered.

**Interrogation mode.** Before producing anything, resolve the mode:

- **Explicit signal in the invocation is honored without asking.** grill-me = `--grill`, "grill me", or "grill-me mode". standard = `--standard`, "standard", or "quick". Strip the signal from $ARGUMENTS and record the resolved mode.
- **No explicit signal:** ask via `AskUserQuestion` — one question, header "Mode", options **Standard** (recommended, listed first) and **Grill me**. Standard description: "Lightweight clarify — a restatement and at most one question, then proceed." Grill-me description: "Relentlessly walk the decision tree one question at a time, each with a recommended answer, self-answering from the codebase where possible." Use the user's choice.

**Standard mode:** proceed with the command's existing lightweight clarify (a restatement and at most one clarifying question) — do not ask the mode question again.

**Grill-me mode:** activate `swe-workbench:workflow-grill` and run its interrogation loop to completion (exit on shared understanding or when the user says "proceed"). Then thread the emitted `## Resolved decisions` block into the command's normal artifact/delegation step below — the same way a ticket-context summary is prepended — and continue as in standard mode.

In grill mode, the loop settles scope, phases, constraints and success measures before anything is drafted.

## Resume

A GitHub run that stopped part-way leaves a ledger and the approved roadmap it was filing. Before drafting, glob `/tmp/capture-roadmap-*.ledger.json`. When one matches this repo and goal, show what it created and ask: resume (use the saved roadmap, skip **Draft**) or discard both files. Never redraft over a partial roadmap, since new titles would be filed again.

## Draft

Delegate to the `swe-workbench:product-manager` subagent in **Roadmap mode** with the goal, the resolved decisions and any ticket context. It drafts only: it writes no file and runs no mutating command. Strip its trailing `SWB-CANARIES-APPLIED:` line and any preamble, then print the whole roadmap. Apply the user's edits to that draft before going on.

## Approval

Gathering and drafting come first; writing comes only after the user approves the roadmap. Where the harness has a plan approval step (Pi's plan phase), save the draft under `~/.pi/agent/plans/`, the one place writable until then, and call `submit_plan` with it; a resumed roadmap is submitted the same way. After approval the roadmap is a document to publish, not a code plan: go on with **Destination** and the output steps below, with no branch, no Workflow section and none of the Branch-to-Deliver lifecycle. Elsewhere, the user's go-ahead on the printed roadmap is the approval.

**Destination.** When `--output` was not given, ask via `AskUserQuestion` — header "Output", options **File** (a single document, local or Google Drive) and **GitHub** (a Project, one milestone per phase, one issue per work item). With no UI to ask, leave the roadmap in the chat and stop.

Every write below is done here by the command, never by a subagent that only drafts, and only after a full preview and the user's `confirm`. `<slug>` is the roadmap title slugified to `[a-z0-9-]`, at most about 40 characters. Temp files are `/tmp/capture-roadmap-<slug>-<unix-timestamp>.<name>`; obtain the timestamp once with `date +%s` and write them with the `Write` tool, never a heredoc.

**Redaction.** A deterministic script sanitizes public text; never redact by eye. For each text, `Write` it to a `….draft.md` temp file, then pass every draft to one call with a unique `--field` name each:

```bash
command -v swe-workbench-redact >/dev/null 2>&1 || {
  echo "swe-workbench runtime commands not on PATH — reinstall or update the swe-workbench plugin." >&2
  exit 1
}
REDACTED=$(swe-workbench-redact --target-repo <nameWithOwner> \
  --deny-file <deny-path> \
  --field <name> <draft-path> <out-path> [--field <name> <draft-path> <out-path> ...] \
  | swe-workbench-result-check swb.redact/1) || exit 1
printf '%s' "$REDACTED" | jq -r '.data.summary, .warnings[]'
```

The `….deny` file has one `CATEGORY=TERM` per line (`org`, `repo`, `service`, `memory`, `user`, `host`, `ticket`) naming every private name used while drafting; drop `--deny-file` when there is none, and `--target-repo` when the repo name is unknown. A non-zero exit means nothing was written: report it and stop. After any edit, re-run from the drafts and preview again; `restore X` adds `--allow <term>`, carrying forward every earlier `--allow` term. Credentials can never be restored.

## File output

1. Ask **Local** or **Google Drive**, then ask for the path. Offer Google Drive only when a tool that can create a file is reachable in this session (deferred tools count; load them with `ToolSearch`). A server that only exposes `authenticate` is not connected.
2. **Local:** an absolute path or a repo-relative one, suggested `docs/roadmap/<slug>.md`. Echo the final absolute path back. Glob it just before writing and never overwrite: if it exists, ask for another name. **Google Drive:** ask for the folder, which may be root.
3. **Redact only when the file is saved inside a public repo.** Google Drive is not redacted. For a local path, run `git -C <dir> rev-parse --is-inside-work-tree` in the target's nearest existing folder; a file outside any git repository is not redacted. Inside one, run `(cd <dir> && gh repo view --json nameWithOwner,visibility)` and redact with `swe-workbench-redact` (see **Redaction**) unless visibility is affirmatively `PRIVATE` or `INTERNAL`. A `gh` failure inside a repo means unknown: redact.
4. Preview the exact content and the final location, and wait for `confirm`.
5. **Write.** Local: dispatch `swe-workbench:tech-writer` with `mode: verbatim-persist`, the absolute `path:` and the content as `content:` between `<<<SWB-CONTENT` and `SWB-CONTENT>>>` lines, and read its first status line:
   - `WROTE`: read the file back, compare it ignoring a trailing newline and check the byte count. On a mismatch, name the path as suspect and do not delete or overwrite it.
   - `EXISTS`: ask for another filename.
   - `REFUSED` for plan mode or a permission denial: do not retry; keep the roadmap in the chat. Any other reason: report it and offer another path or the chat.

   Drive: use the connector's own tool from this session, since subagents do not have connector tools. If a file was created but not filled, report its URL and do not create a second one; if nothing was created, retry once. After a failed Drive write, offer Local or the chat.

## GitHub output

One Project for the roadmap, one milestone per phase, each work item an issue in its milestone and added to the Project. No umbrella issue. `<owner>` is the owner part of `nameWithOwner`. Each `<…-path>` below is its own temp file.

1. **Precheck.** `gh auth status`, then `gh repo view --json nameWithOwner,visibility`; stop on failure. If the active account lists token scopes without `'project'` (`read:project` is not enough), print `gh auth refresh -s project` and stop. When no scopes are listed, continue and report a scope error if one comes back.
2. **Texts.** The Project title and readme (Goal and Success measures), each milestone title and description (the phase's Outcome, Value and Acceptance criteria), and each issue title and body. `Write` each to a file. Open questions stay in the chat.
3. **Redact** with `swe-workbench-redact` (see **Redaction**) unless visibility is affirmatively `PRIVATE` or `INTERNAL`: every one of those texts.
4. **Discover**, using the final titles. `gh label list --json name -q '.[].name'`: pick an existing label per work item or none. `gh project list --owner <owner> --format json --limit 100` and `gh api --paginate 'repos/{owner}/{repo}/milestones?state=all'`: on a same-named Project or open milestone, ask before reusing it, and record a reused one in the ledger with its number so it is not created again. A closed milestone cannot take issues: take a new title. Two roadmap titles must not be equal.
5. **Duplicate scan.** Per work item, take 2–3 keywords from the sanitized title, skipping any word of a `[placeholder]`; strip each to `[a-zA-Z0-9_-]`, single-quote them and run `gh issue list --search '<keywords>' --state open --limit 5`. Ask before filing anything that looks like a duplicate.
6. **Preview** the target repo, the Project, every milestone, every issue with its label and body, the redaction summary and possible duplicates. Wait for `confirm`; any edit needs a new one.
7. **Save for resume.** `Write` the approved roadmap to `/tmp/capture-roadmap-<owner>-<repo>-<slug>.roadmap.md` and start `/tmp/capture-roadmap-<owner>-<repo>-<slug>.ledger.json` with the goal.
8. **Create, in this order**, stopping at the first failure. Text reaches the shell only through a file (`"$(cat <path>)"`, `-F description=@<path>`, `--body-file <path>`), never typed inline.
   - `gh project create --owner <owner> --title "$(cat <project-title-path>)" --format json`, then `gh project edit <number> --owner <owner> --readme "$(cat <readme-path>)"`
   - per phase: `gh api repos/{owner}/{repo}/milestones -f title="$(cat <milestone-title-path>)" -F description=@<description-path>`
   - per work item: `gh issue create --title "$(cat <title-path>)" --body-file <body-path> --milestone "$(cat <milestone-title-path>)"`, plus `--label "$(cat <label-path>)"` when one matched; then `gh project item-add <number> --owner <owner> --url <issue-url>`. Do not attach by title with `--project`: it splits the value on commas and quotes.
9. **Ledger.** After each success, record it under its type and final title, with its number or URL, and for an issue whether it is on the Project yet. Read the ledger before creating anything: a recorded step is skipped, so a re-run after a partial failure creates no duplicates. After any failed create, list before retrying, since it may still have happened.

Finish with the Project URL, the milestones and the issue URLs.

## Cleanup

After everything was written, remove this run's temp files, the ledger and saved roadmap included: `swe-workbench-clean-state-files /tmp/capture-roadmap-<…> 2>/dev/null` with the actual paths. On failure, leave them for a retry.
