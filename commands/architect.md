---
description: Author an ADR, RFC, or cross-service contract via the architect subagent
argument-hint: <decision question> [--grill | --standard]
---

<!-- swb-phase: plan -->

Decision: $ARGUMENTS

If $ARGUMENTS contains a ticket reference, invoke `swe-workbench:ticket-context` first and prepend its structured summary to the delegation context below. Skip if $ARGUMENTS is free-text with no recognizable ref. (Trigger patterns are defined in that skill's "When to invoke" section.)

**Interrogation mode.** Before producing anything, resolve the mode:

- **Explicit signal in the invocation is honored without asking.** grill-me = `--grill`, "grill me", or "grill-me mode". standard = `--standard`, "standard", or "quick". Strip the signal from $ARGUMENTS and record the resolved mode.
- **No explicit signal:** ask via `AskUserQuestion` — one question, header "Mode", options **Standard** (recommended, listed first) and **Grill me**. Standard description: "Lightweight clarify — a restatement and at most one question, then proceed." Grill-me description: "Relentlessly walk the decision tree one question at a time, each with a recommended answer, self-answering from the codebase where possible." Use the user's choice.

**Standard mode:** proceed with the command's existing lightweight clarify (a restatement and at most one clarifying question) — do not ask the mode question again.

**Grill-me mode:** activate `swe-workbench:workflow-grill` and run its interrogation loop to completion (exit on shared understanding or when the user says "proceed"). Then thread the emitted `## Resolved decisions` block into the command's normal artifact/delegation step below — the same way a ticket-context summary is prepended — and continue as in standard mode.

Delegate to the `swe-workbench:architect` subagent. Its output must include:

1. **Decision** — one paragraph stating what was chosen and why.
2. **Context & forcing function** — why this decision is needed now.
3. **Options considered** — table or bullets; all four sub-fields required for each option: strengths, weaknesses, operational cost, reversibility classification (one-way / two-way door).
4. **Consequences** — positive and negative; what becomes easier and what becomes harder or more expensive.
5. **Open questions** — what remains undecided and why it is safe to defer.
6. **References** — RFC numbers, prior ADRs, principle skills consulted, external standards cited.

**Save the doc.** The subagent only drafts; you place the doc. Do this after the draft comes back, on every run — the destination is asked every run and never persisted or remembered between runs.

1. **Preview first.** Print the subagent's full draft. Nothing is written before the user has seen it. The doc is the artifact body only: strip the trailing `SWB-CANARIES-APPLIED:` line and any preamble before previewing, and save exactly that stripped text. Keep the stripped draft in the chat so a later save needs no new architect dispatch.
2. **Find the repo folder** (before asking). Root = `git rev-parse --show-toplevel`, so the path stays inside the current worktree. If it fails (not a git repo, bare repo), omit the Repo option and mark Local path as recommended. Glob for `docs/adr`, `docs/adrs`, `docs/decisions`, `doc/adr` and `docs/rfcs`; if an `.adr-dir` file exists, read its one-line content and use that folder as the ADR folder, but only when it resolves under the root (otherwise ignore it). Pick the folder by the shape of the doc:
   - **ADR:** `.adr-dir`'s folder, else the first match above, else `docs/adr`; filename the next `NNNN-<slug>.md`, matching the width and prefix of existing files (`0001` in a new folder).
   - **RFC:** `docs/rfcs/`, numbered the same way when existing files are numbered.
   - **Other shapes** from `swe-workbench:principle-technical-proposals`: an existing matching folder (`docs/design`, `docs/proposals`, …), otherwise `docs/proposals/<slug>.md`.

   The slug comes from the Decision line or title, slugified to `[a-z0-9-]` with no path separators and at most about 60 characters; the final absolute path must sit inside the chosen folder. If the folder does not exist, say "new folder" in the option. An existing file is never overwritten, whatever the doc shape (ADRs are immutable).
3. **Find connectors** (never assumed). A connector counts only when a tool that can create a doc is reachable in this session — deferred tools listed by name count; load them with `ToolSearch` before calling: Google Drive (a Drive create-file tool), Confluence (Atlassian `createConfluencePage`), Notion (a Notion create-page tool). Match on capability, not exact tool names. A server that only exposes `authenticate` / `complete_authentication` is not connected: hide its option.
4. **Ask** via `AskUserQuestion`, header "Save to", at most 4 options:
   - **Repo (Recommended)**: the description shows the exact proposed path. It is a suggestion, never a silent default.
   - **Local path**: any folder, including outside the repo.
   - A connector option, only if one was detected. With exactly one, name it directly (e.g. "Confluence"). With two or more, show one "Connected doc tool" option that leads to a follow-up question listing them.
   - **Chat only**: nothing is written.

   With no UI to ask (headless), treat it as Chat only.
5. **Write.**
   - **Repo / Local path:** Local path asks one follow-up for the folder; the path must be absolute after `~` expansion (re-ask if it is relative) and the filename defaults to `<slug>.md`. Echo the final absolute path in that question so a typo is caught. Glob the exact target path just before dispatch; if it exists, handle it as below. Then dispatch `swe-workbench:tech-writer` with `mode: verbatim-persist`, the absolute `path:` and the stripped draft as `content:`, between `<<<SWB-CONTENT` and `SWB-CONTENT>>>` lines. Afterwards read the file back and compare it to the draft (ignoring a trailing newline) and check the `WROTE` byte count. On a mismatch, name the path as suspect, never delete or overwrite it, and offer Local path with a new filename or Chat only.
   - **Connector:** ask one follow-up for the location (Drive folder, which may be root; Confluence space; Notion parent page), then write with that connector's own tool from this session — subagents do not have connector tools. If the write fails after a doc was created but not filled, report its URL and do not create a second one. If nothing was created (auth, quota), one retry is fine. Either way, then offer Local path or Chat only.
   - **Chat only:** no write and no tool call; the doc stays in the chat.
   - **Write refused** (plan mode or a permission denial, from the harness or in a `REFUSED` reason): do not retry. Leave the doc in the chat and tell the user to ask for the save again after leaving plan mode; reuse the draft in the chat, with no new architect dispatch.
   - **Tech-writer status:** read the first status line of its reply (`WROTE`, `EXISTS` or `REFUSED`; the canary line follows it). On any other `REFUSED` reason, report it and offer Local path or Chat only.
   - **File already exists:** `EXISTS <path>`. For numbered shapes (ADR, numbered RFC) take the next free number; otherwise ask once for a different filename or Chat only. Never fall back to overwriting.

**Plan output:** If you (the orchestrator) author a plan based on the subagent's response **and that plan modifies the codebase** (fix / make / implement) — whether saved to a plan file or passed to `ExitPlanMode` — first activate `swe-workbench:workflow-development` in **Mode A** and embed the rendered `## Workflow` section in the plan per `skills/workflow-development/templates/plan-workflow-section.md`. Run the skill's project-detection (`git branch -a`, `git log --oneline -20`, Makefile grep, PR-template lookup) so the placeholders are substituted from this repo, not left as `[[detect:…]]`. Skip Mode A if the plan is pure analysis, design recommendation, or any output that does not introduce file edits — the Workflow section's phases (Branch / Verify / Deliver) do not apply. Saving the doc is not a code-changing plan: no Mode A, no branch, no commit.
