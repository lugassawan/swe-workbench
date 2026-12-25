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

## Draft

Delegate to the `swe-workbench:product-manager` subagent in **Roadmap mode** with the goal, the resolved decisions and any ticket context. It drafts only: it writes no file and runs no mutating command. Strip its trailing `SWB-CANARIES-APPLIED:` line and any preamble, then print the whole roadmap. Apply the user's edits to that draft before going on.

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
```

The `….deny` file has one `CATEGORY=TERM` per line (`org`, `repo`, `service`, `memory`, `user`, `host`, `ticket`) naming every private name used while drafting; drop `--deny-file` when there is none. A non-zero exit means nothing was written: report it and stop. Print `.data.summary` and each warning. After any edit, re-run from the drafts and preview again; `restore X` adds `--allow <term>`, carrying forward earlier ones. Credentials can never be restored.

## File output

1. Ask **Local** or **Google Drive**, then ask for the path. Offer Google Drive only when a tool that can create a file is reachable in this session (deferred tools count; load them with `ToolSearch`). A server that only exposes `authenticate` is not connected.
2. **Local:** an absolute path or a repo-relative one, suggested `docs/roadmap/<slug>.md`. Echo the final absolute path back. Glob it just before writing and never overwrite: if it exists, ask for another name. **Google Drive:** ask for the folder, which may be root.
3. **Redact only when the file is saved inside a public repo.** Run `gh repo view --json nameWithOwner,visibility` from the target's nearest existing folder. A file outside any git repository, or bound for Google Drive, is not redacted. Inside a repo, redact unless visibility is affirmatively `PRIVATE` or `INTERNAL`, using **Redaction** above (`swe-workbench-redact`).
4. Preview the exact content and the final location, and wait for `confirm`.
5. **Write.** Local: dispatch `swe-workbench:tech-writer` with `mode: verbatim-persist`, the absolute `path:` and the content as `content:` between `<<<SWB-CONTENT` and `SWB-CONTENT>>>` lines; read its first status line (`WROTE`, `EXISTS` or `REFUSED`), then read the file back and compare. On a mismatch, name the path as suspect and do not delete or overwrite it. Drive: use the connector's own tool from this session, since subagents do not have connector tools. If a file was created but not filled, report its URL and do not create a second one; if nothing was created, retry once. A refused write (plan mode or a permission denial) is not retried: keep the roadmap in the chat.

## GitHub output

One Project for the roadmap, one milestone per phase, each work item an issue in its milestone and added to the Project. No umbrella issue.

1. **Precheck.** `gh auth status`, then `gh repo view --json nameWithOwner,visibility`; stop on failure. If the listed token scopes lack `project`, print `gh auth refresh -s project` and stop.
2. **Discover.** `gh label list --json name -q '.[].name'`: pick an existing label per work item or none. `gh project list --owner <owner> --format json --limit 100` and `gh api --paginate 'repos/{owner}/{repo}/milestones?state=all'`: on a same-named Project or milestone, ask before reusing it; if declined, take a new title, since issues are attached by title.
3. **Redact** with `swe-workbench-redact` (see **Redaction**) unless visibility is affirmatively `PRIVATE` or `INTERNAL`: the Project title, every milestone title and description, and every issue title and body.
4. **Duplicate scan.** Per work item, take 2–3 keywords from the sanitized title, strip each to `[a-zA-Z0-9_-]`, single-quote them and run `gh issue list --search '<keywords>' --state open --limit 5`. Ask before filing anything that looks like a duplicate.
5. **Preview** the target repo, the Project, every milestone, every issue with its label and body, the redaction summary and possible duplicates. Wait for `confirm`; any edit needs a new one.
6. **Create, in this order**, stopping at the first failure. Text reaches the shell only through a file (`"$(cat <path>)"`, `-F description=@<path>`, `--body-file <path>`), never typed inline.
   - `gh project create --owner <owner> --title "$(cat <path>)" --format json`
   - per phase: `gh api repos/{owner}/{repo}/milestones -f title="$(cat <path>)" -F description=@<path>`
   - per work item: `gh issue create --title "$(cat <path>)" --body-file <path> --milestone "$(cat <path>)" --project "$(cat <path>)"`, plus `--label` when one matched
7. **Ledger.** After each success, record the number or URL in `/tmp/capture-roadmap-<owner>-<repo>-<slug>.ledger.json`. Read it before creating anything: a recorded entry is skipped, so a re-run after a partial failure creates no duplicates. A create that failed without an answer may still have happened: list it before retrying.

Finish with the Project URL, the milestones and the issue URLs.

## Cleanup

After everything was written, remove this run's temp files, the ledger included: `swe-workbench-clean-state-files /tmp/capture-roadmap-<…> 2>/dev/null` with the actual paths. On failure, leave them for a retry.
