---
description: Author an architecture proposal doc (ADR, RFC, design doc, and more) via the architect subagent
argument-hint: "<decision question> [--type <adr|rfc|design-doc|one-pager|spike|migration|deprecation|build-vs-buy|process>] [--grill | --standard]"
---

<!-- swb-phase: plan -->

Decision: $ARGUMENTS

If $ARGUMENTS contains a ticket reference, invoke `swe-workbench:ticket-context` first and prepend its structured summary to the delegation context below. Skip if $ARGUMENTS is free-text with no recognizable ref. (Trigger patterns are defined in that skill's "When to invoke" section.)

**Doc type.** Resolve which proposal doc to author before the mode below, so a grill loop works toward the chosen template's sections. The type maps to a template in `swe-workbench:principle-technical-proposals`:

`adr` → `adr.md`, `rfc` → `rfc.md`, `design-doc` → `design-doc.md`, `one-pager` → `one-pager.md`, `spike` → `spike-report.md`, `migration` → `migration-plan.md`, `deprecation` → `deprecation.md`, `build-vs-buy` → `build-vs-buy.md`, `process` → `process-change.md`.

- **`--type <value>` or `--type=<value>` in $ARGUMENTS:** match the flag as a whole token (`--typeahead` is not it). Remove the flag and its single value token (or the one `--type=<value>` token) from $ARGUMENTS, and use the value, exactly as written and case-sensitive, without asking. If the value is not in the list above, is missing (`--type` last, or followed by another `--` flag), or `--type` appears more than once, print `unknown --type '<value>'; valid: adr, rfc, design-doc, one-pager, spike, migration, deprecation, build-vs-buy, process` and stop.
- **No `--type`:** invoke `swe-workbench:principle-technical-proposals` via `Skill` and infer the type whose row in its "Which template?" table best matches the question. Ignore the `tech-spec.md` row, which is not a doc type; with no clear match, infer `adr`. Then ask via `AskUserQuestion` — one question, header "Doc type", the inferred type listed first and marked "(Recommended)", followed by the 2–3 next most plausible types (the tool allows at most 4 options; "Other" covers the rest). Ask in both standard and grill modes. Use the user's choice; if a free-text "Other" answer is not in the list above, re-ask once, then fall back to the inferred type.
- **Grill mode:** pass the resolved type and its template name to `swe-workbench:workflow-grill` as context, so its questions work toward that template's sections.

**Interrogation mode.** Before producing anything, resolve the mode:

- **Explicit signal in the invocation is honored without asking.** grill-me = `--grill`, "grill me", or "grill-me mode". standard = `--standard`, "standard", or "quick". Strip the signal from $ARGUMENTS and record the resolved mode.
- **No explicit signal:** ask via `AskUserQuestion` — one question, header "Mode", options **Standard** (recommended, listed first) and **Grill me**. Standard description: "Lightweight clarify — a restatement and at most one question, then proceed." Grill-me description: "Relentlessly walk the decision tree one question at a time, each with a recommended answer, self-answering from the codebase where possible." Use the user's choice.

**Standard mode:** proceed with the command's existing lightweight clarify (a restatement and at most one clarifying question) — do not ask the mode question again.

**Grill-me mode:** activate `swe-workbench:workflow-grill` and run its interrogation loop to completion (exit on shared understanding or when the user says "proceed"). Then thread the emitted `## Resolved decisions` block into the command's normal artifact/delegation step below — the same way a ticket-context summary is prepended — and continue as in standard mode.

Delegate to the `swe-workbench:architect` subagent with `Doc type: <type> (template: <file>.md)` in the delegation context, using the resolved type and its template file from the map above (the templates live under `templates/` in `swe-workbench:principle-technical-proposals`, for example `templates/adr.md`). The subagent renders that template's sections plus the shared rigor (constraints, options with reversibility, at least one invalidating risk, references); the template is the only place that defines sections, so do not restate them here. For `adr` the response also carries a proposed target path. The subagent has no `Write` tool: it drafts and proposes the path but does not create the file, so present both to the user and do not report the ADR as saved.

**Plan output:** If you (the orchestrator) author a plan based on the subagent's response **and that plan modifies the codebase** (fix / make / implement) — whether saved to a plan file or passed to `ExitPlanMode` — first activate `swe-workbench:workflow-development` in **Mode A** and embed the rendered `## Workflow` section in the plan per `skills/workflow-development/templates/plan-workflow-section.md`. Run the skill's project-detection (`git branch -a`, `git log --oneline -20`, Makefile grep, PR-template lookup) so the placeholders are substituted from this repo, not left as `[[detect:…]]`. Skip Mode A if the plan is pure analysis, design recommendation, or any output that does not introduce file edits — the Workflow section's phases (Branch / Verify / Deliver) do not apply.
