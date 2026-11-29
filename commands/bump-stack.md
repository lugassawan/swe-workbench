---
description: "Plan and execute a coordinated runtime, build-tool, framework, or dependency-stack upgrade"
argument-hint: "<component [version], ...> [--grill | --standard]"
---

<!-- swb-phase: plan -->

Stack targets: $ARGUMENTS

If $ARGUMENTS contains a ticket reference, invoke `swe-workbench:ticket-context` first and prepend its structured summary to the delegation context below. Skip if $ARGUMENTS is free-text with no recognizable ref. (Trigger patterns are defined in that skill's "When to invoke" section.)

## Mode and target normalization

- `--standard` is always an explicit standard signal. Treat bare "standard" or "quick" as a standard signal only when stripping it leaves a target whose first token is not a version; otherwise retain it as a component name. Set `MODE=standard` only when a signal is recognized.
- Explicit grill signals are `--grill`, "grill me", or "grill-me mode"; strip the signal and set `MODE=grill`.
- With no explicit mode signal, set `MODE=grill`. Coordinated upgrades default to requirements interrogation; do not ask a mode question.
- A target is `<component> [version]`. An omitted version requests a stable/LTS proposal for confirmation.
- An unqualified target applies repository-wide. `[module] component version` applies only to that module; a module-qualified target overrides a matching repository-wide target for that module.

## Read-only planning

When `MODE=grill`, activate `swe-workbench:workflow-grill` and run its decision tree to completion. Prepend the emitted `## Resolved decisions` block to the stack-planning context. When `MODE=standard`, restate the target stack and ask at most one clarifying question only if the target set or intended outcome remains ambiguous.

Activate `swe-workbench:workflow-dependency-upgrade` in coordinated-stack mode. Inventory the repository and plan the upgrade without creating a worktree, installing dependencies, writing caches, regenerating lockfiles, or editing files.

## Whole-plan approval

Render a complete read-only stack plan containing:

1. module and declaration-owner inventory, including version drift;
2. current-to-target versions and stable/LTS proposals requiring confirmation;
3. official-source compatibility edges, ordering evidence, breaking-change and verification checklists, plus blockers;
4. a globally ordered DAG of scalar or evidence-backed composite hops; and
5. one revertible commit-range and full-suite gate for every hop.

Unknown, contradictory, unresolved, or cyclic compatibility edges block approval. Do not create a worktree or mutate a repository before the complete plan is approved through the plan gate.

## Approved execution

Only after plan approval, activate `swe-workbench:workflow-development` in Mode B. Execute the frozen plan through `swe-workbench:workflow-dependency-upgrade`: establish a green baseline, run DAG-ready hops sequentially, and advance automatically only after each hop's full verification suite passes. A red hop stops for breakage triage; never begin the next hop.
