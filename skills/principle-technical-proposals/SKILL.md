---
name: principle-technical-proposals
description: Technical proposal and decision docs — design doc, RFC, ADR, one-pager, tech spec, spike report, migration plan, deprecation proposal, build vs buy evaluation, process change. Auto-load when writing a proposal, choosing which doc template fits, or recording an architecture decision.
---
<!-- preload-canary: SWB-PRELOAD-PRINCIPLE-TECHNICAL-PROPOSALS -->

# Technical Proposals

A proposal doc exists to get a decision, not to record effort. Pick the lightest shape that gets the right people to a yes, a no, or a sharper question — then write it so it can be read in one sitting.

Templates live in `templates/` next to this file. Copy one, replace the `<placeholders>`, and delete the `<!-- guidance -->` comments before circulating.

## Which template?

| Situation | Template | Audience | Typical length |
|---|---|---|---|
| Need buy-in before investing design time | `one-pager.md` | Sponsor, tech lead | 1 page |
| Designing a change within one team's ownership | `design-doc.md` | Own team, close reviewers | 3–6 pages |
| Change touches other teams, needs a comment period with a deadline | `rfc.md` | Cross-team engineers, approvers | 4–8 pages |
| Recording a decision that was already made (or is being made) | `adr.md` | Future maintainers | 1 page |
| Design is aligned; need a buildable breakdown | `tech-spec.md` | Implementers, QA | 3–6 pages |
| Time-boxed investigation to answer one question | `spike-report.md` | Whoever commissioned the spike | 1–2 pages |
| Moving data, systems, or callers from state A to state B | `migration-plan.md` | Owners of affected systems, on-call | 2–4 pages |
| Retiring an API, feature, or system | `deprecation.md` | Consumers, support | 1–2 pages |
| Choosing between building in-house and adopting a vendor or OSS tool | `build-vs-buy.md` | Budget owner, tech lead | 2–4 pages |
| Changing how the team works (review, on-call, release cadence) | `process-change.md` | The team affected | 1–2 pages |

Incident write-ups are not proposals — use `swe-workbench:principle-postmortem`.

### Lifecycle rule of thumb

One-pager for buy-in → design doc or RFC to align → ADR to record the decision → tech spec to break it into buildable work. Skip steps the change does not need; a small change may need only an ADR.

- **Design doc** — one team's design; reviewers are close collaborators and feedback is continuous.
- **RFC** — cross-team; has a named approver list and a comment deadline, after which the proposal is accepted, revised, or withdrawn.
- **Tech spec** — written *after* alignment; it is a build plan, not a debate.
- **ADR** — short, immutable record of one decision and its consequences.

## Writing guidance

- **Lead with the bottom line and the ask.** The first paragraph says what you propose and what you need from the reader (approve, comment, choose).
- **State goals *and* non-goals.** Non-goals stop scope arguments before they start.
- **List at least two real alternatives, including "do nothing".** An alternative nobody would pick is a strawman; say what each option costs and why it lost.
- **Make success measurable.** "Faster" is not a criterion; "p95 under 200 ms at current peak load" is.
- **Name the decider and the decision deadline.** A proposal without an owner of the decision drifts.
- **Carry a status field.** Draft, In review, Accepted, Rejected, Superseded — readers must know whether the doc is live.
- **ADRs are immutable.** To change a decision, write a new ADR that supersedes the old one and link both ways; never edit the original's decision.
- **Keep it short enough to be read.** Move long analysis to an appendix and link it.

## Cross-references

- `swe-workbench:principle-postmortem` — incident documents and action-item discipline.
- `swe-workbench:principle-release-engineering` — rollout and rollback sections of design docs and migration plans.
- `swe-workbench:principle-api-design` — API versioning and deprecation strategy for `deprecation.md`.
- `swe-workbench:principle-data-modeling` — expand-contract schema changes inside migration plans.
- `swe-workbench:principle-cost-awareness` — total cost of ownership in `build-vs-buy.md`.
