# Cost audit — swe-workbench plugin

**Snapshot date:** 2026-05-10  
**Baseline usage observation:** 71% of 24 h Claude usage attributed to swe-workbench; `/swe-workbench:ticket-context` (30%) + subagents (19%) ≈ 49% of total.  
**Purpose:** Data-driven tier assignment. See `cost-tiers.md` for the forward-looking convention.

---

## Agents

At audit time, 14 agents shipped with `model: sonnet`; `swe-workbench:product-designer` was added in a subsequent PR. Four (dependency-auditor, product-manager, tech-writer, test-writer) were flipped to `model: haiku` in this PR; see the Recommended tier column. None invoke the `Agent` or `Task` tool (verified by `grep -r 'Agent\|Task' agents/ --include='*.md'` at snapshot) — subagent spawning is exclusively via the orchestrating Claude session.

| Surface | Path | Current model | Spawns subagents? | Recommended tier | Notes |
|---|---|---|---|---|---|
| accessibility-auditor | `agents/accessibility-auditor.md` | sonnet | No | M | Depth-first WCAG reasoning; pattern-matching but requires ARIA/keyboard judgment |
| architect | `agents/architect.md` | sonnet | No | M–L | ADR/RFC authoring; multi-system reasoning; keep on sonnet |
| auditor | `agents/auditor.md` | sonnet | No | M–L | Multi-domain cold-start sweep; calibration and counter-evidence require reasoning |
| debugger | `agents/debugger.md` | sonnet | No | M | Delegates investigation to `systematic-debugging` skill; fix is minimal but judgment-bearing |
| dependency-auditor | `agents/dependency-auditor.md` | sonnet | No | **S → haiku** | Reads manifests, reports versions/licenses; mechanical extraction, low reasoning density. Watch window: GPL/AGPL transitive in MIT projects, SSPL/BUSL/Commons-Clause, per-version license changes, dev-only vs. production viral scope — any relational license judgment that misclassifies to lower severity is a revert trigger. |
| migrator | `agents/migrator.md` | sonnet | No | M–L | Expand-backfill-switch-contract reasoning across deployments; phase correctness is high-stakes |
| performance-tuner | `agents/performance-tuner.md` | sonnet | No | M | Profile-driven; delegates to `swe-workbench:principle-performance` skill; hotspot ranking requires judgment |
| product-designer | `agents/product-designer.md` | sonnet | No | M | Depth-first UX review; usability heuristic judgment and design-system compliance require reasoning |
| product-manager | `agents/product-manager.md` | sonnet | No | **S → haiku** | Formats rough ideas into structured GitHub issues; template discovery + fill is mechanical |
| refactorer | `agents/refactorer.md` | sonnet | No | M | Fowler-catalog steps; behavior-preservation invariant needs correctness judgment |
| reviewer | `agents/reviewer.md` | sonnet | No | M–L | Five-axis PR review (correctness, security, design, tests, comment quality); correctness judgment is high-stakes |
| security-auditor | `agents/security-auditor.md` | sonnet | No | L | OWASP depth-first; exploitability assessment requires strong reasoning |
| senior-engineer | `agents/senior-engineer.md` | sonnet | No | L | Architectural advice; trade-off synthesis; one-way-door assessment |
| tech-writer | `agents/tech-writer.md` | sonnet | No | **S → haiku** | Generates docs from diffs and context; prose transformation with existing tone-matching |
| test-writer | `agents/test-writer.md` | sonnet | No | **S → haiku** | Writes behavioural tests in idiomatic style; mechanical code generation given a spec. Watch: test-writer auto-detects framework, reads existing tests, and invokes `swe-workbench:principle-tdd`/`swe-workbench:principle-testing` skills — multi-step steps that haiku may skip. Revert if Skill invocations are skipped or framework detection regresses. |

**Tier S agents (flipped to haiku in this PR):** dependency-auditor, product-manager, tech-writer, test-writer  
**Tier M/L agents (unchanged):** accessibility-auditor, architect, auditor, debugger, migrator, performance-tuner, product-designer, refactorer, reviewer, security-auditor, senior-engineer

---

## Skills

Skills have no `model:` field — they are prose instructions injected into the invoking session's context. Tier here reflects the cognitive load the skill places on the host model, which informs future decisions (e.g., whether to downgrade the invoking session or guard the skill behind a model check).

| Surface | Path | Current model | Spawns subagents? | Recommended tier | Notes |
|---|---|---|---|---|---|
| language-bash | `skills/language-bash/` | N/A | No | M | Language idioms reference |
| language-go | `skills/language-go/` | N/A | No | M | Language idioms reference |
| language-java | `skills/language-java/` | N/A | No | M | Language idioms reference |
| language-kotlin | `skills/language-kotlin/` | N/A | No | M | Language idioms reference |
| language-python | `skills/language-python/` | N/A | No | M | Language idioms reference |
| language-rust | `skills/language-rust/` | N/A | No | M | Language idioms reference |
| language-swift | `skills/language-swift/` | N/A | No | M | Language idioms reference |
| language-typescript | `skills/language-typescript/` | N/A | No | M | Language idioms reference |
| principle-accessibility | `skills/principle-accessibility/` | N/A | No | M | WCAG guidance |
| principle-api-design | `skills/principle-api-design/` | N/A | No | M | REST/gRPC conventions |
| principle-clean-architecture | `skills/principle-clean-architecture/` | N/A | No | M | Dependency-inversion patterns |
| principle-clean-code | `skills/principle-clean-code/` | N/A | No | M | Naming / function-size rules |
| principle-concurrency | `skills/principle-concurrency/` | N/A | No | M | Thread/async safety patterns |
| principle-cost-awareness | `skills/principle-cost-awareness/` | N/A | No | M | Token-spend heuristics |
| principle-data-modeling | `skills/principle-data-modeling/` | N/A | No | M | Schema design guidance |
| principle-ddd | `skills/principle-ddd/` | N/A | No | M | Domain-driven design patterns |
| principle-design-patterns | `skills/principle-design-patterns/` | N/A | No | M | GoF / structural patterns |
| principle-distributed-systems | `skills/principle-distributed-systems/` | N/A | No | M | CAP, eventual consistency |
| principle-error-handling | `skills/principle-error-handling/` | N/A | No | M | Error propagation patterns |
| principle-event-driven | `skills/principle-event-driven/` | N/A | No | M | Event sourcing / pub-sub |
| principle-i18n | `skills/principle-i18n/` | N/A | No | M | Localization patterns |
| principle-observability | `skills/principle-observability/` | N/A | No | M | Logging/tracing/metrics |
| principle-performance | `skills/principle-performance/` | N/A | No | M | Profile-first optimization |
| principle-product-design | `skills/principle-product-design/` | N/A | No | M | UX and product design heuristics; usability judgment, visual hierarchy, interaction design |
| principle-resiliency | `skills/principle-resiliency/` | N/A | No | M | Retry/circuit-breaker patterns |
| principle-security | `skills/principle-security/` | N/A | No | M | OWASP-aligned security guidance |
| principle-solid | `skills/principle-solid/` | N/A | No | M | SOLID principles |
| principle-tdd | `skills/principle-tdd/` | N/A | No | M | Red-green-refactor discipline |
| principle-testing | `skills/principle-testing/` | N/A | No | M | Test strategy (unit/int/e2e) |
| principle-version-control | `skills/principle-version-control/` | N/A | No | M | Git workflow conventions |
| ticket-context | `skills/ticket-context/` | N/A | No | **S** | Pure fetch-and-format; no reasoning; high-frequency invocation (30% of session spend at baseline) |
| workflow-bug-triage | `skills/workflow-bug-triage/` | N/A | No | M | Triage orchestration prose |
| workflow-cleanup-merged | `skills/workflow-cleanup-merged/` | N/A | No | M | Branch/worktree cleanup steps |
| workflow-codebase-audit | `skills/workflow-codebase-audit/` | N/A | No | M | Audit orchestration prose |
| workflow-commit-and-pr | `skills/workflow-commit-and-pr/` | N/A | No | M | Commit + PR creation steps |
| workflow-development | `skills/workflow-development/` | N/A | No | L | 5-phase lifecycle orchestration; delegates to multiple sub-skills |
| workflow-pr-review | `skills/workflow-pr-review/` | N/A | No | M | PR review orchestration prose |
| workflow-worktree-session | `skills/workflow-worktree-session/` | N/A | No | M | Worktree session management |

---

## Token-spend hot spots at baseline

| Rank | Surface | Share of 24 h usage | Action taken |
|---|---|---|---|
| 1 | `swe-workbench:ticket-context` skill | ~30% | Skill body tightened in this PR |
| 2 | Subagents attributed to swe-workbench | ~19% | 4 Tier-S agents flipped to haiku |
| 3 | All other swe-workbench surfaces | ~22% | No change; monitor. If any single surface exceeds 15% for 3 consecutive days, open a cost-audit follow-up. |

**Post-merge:** compare against this baseline after one representative day of use. Log delta as a comment on issue #160.

---

## Re-tier pass — 2026-08-21 (#612)

Deliberate per-agent pass over all 22 shipped agents (17 `sonnet`, 5 `haiku`, 0 `opus` at
start), applying the reasoned-promotion path added to `cost-tiers.md` in this same PR.
Explicitly not a blanket bump — most agents keep their existing tier. See `cost-tiers.md`
for the decision rubric (silent failure / one-way door / adversarial reasoning /
frequency×delta veto) applied below. This section is additive; the 2026-05-10 snapshot
above is left untouched as a historical record.

**Bumped to opus (4):**

| Agent | Rationale |
|---|---|
| architect | Output is a durable published artifact (ADR/RFC) with no automatic downstream gate; must surface unstated constraints/risks; invoked only for major design decisions, not per-PR |
| migrator | Phase 5 (Contract) is explicitly not reversible; the agent authors its own advance-gate metrics, so a blind spot in its call-site mapping propagates into the very check meant to catch it; migrations are occasional, not per-PR |
| security-auditor | A missed exploitability judgment ships a real vulnerability unnoticed; its output is a de facto security clearance once merged; targeted at security-sensitive diffs only, not every PR |
| senior-engineer | Criterion 3 (absence-detection): explicit escalation target for an unresolved architectural fork another worker couldn't judge itself, precisely because nothing downstream can independently validate the trade-off analysis; consult-only, not per-PR |

**Kept on sonnet (13):**

| Agent | Rationale |
|---|---|
| accessibility-auditor | Applies a fixed WCAG catalog to what's present in a diff, not absence-hunting; advisory, human-reviewed; dispatched on most frontend PRs |
| auditor | Breadth sweep against a known checklist, not novel adversarial reasoning; advisory report only, never merged/published |
| code-impl | Every change passes through Phase 3 Verify + Phase 4 Review before landing; highest-frequency agent in the delegated-implementation path |
| conflict-resolver | Bounded to one file's hunks; recommendation still goes through the normal Verify/Review pipeline before merge |
| contributor-auditor | Checklist-driven evidence gathering against a fixed rubric; explicitly advisory only — never posts to the PR |
| debugger | Self-verifying by construction — regression test must fail before the fix and pass after; high frequency |
| e2e-test-writer | Output is spec files only (no production-code edit rights); e2e-test-verifier runs and validates every spec immediately after |
| performance-tuner | Matches a profiled root cause to a fixed optimization-pattern library; no Edit tool, advisory only |
| product-designer | Nielsen's 10 heuristics plus explicit checklist axes — catalog application; advisory, diff-scoped |
| redundancy-assessor | Built-in tier guardrail already contains the risk: AUTO-APPLY restricted to whole-file + zero-refs matches, anything ambiguous forced to ESCALATE |
| refactorer | Hard test-gate discipline (green between steps, revert on red) makes silent failure structurally unlikely; high frequency |
| reviewer | Dispatched on effectively every PR; five-axis review is explicitly moderate-depth breadth, not adversarial depth, by its own boundary docs |
| test-reviewer | Advisory-only, never edits test files itself; categories are enumerable and pattern-matchable |

**Unchanged (haiku, out of scope for this pass):** dependency-auditor, e2e-test-verifier,
product-manager, tech-writer, test-writer.

**Enforcement:** `tests/test_agent_model_tiers.py` pins every agent's `model:` to the table
above and asserts every `opus` agent is named in this section — the tier cannot drift
silently.

**On the Pi Coding Agent:** this audit's tier assignments (the `model:` frontmatter values
themselves) are harness-agnostic — they apply to Pi the same as Claude Code. How a tier resolves
to an actual model differs, though: see `cost-tiers.md`'s "On the Pi Coding Agent" section for
`pi/extensions/model-policy.ts`'s exact-id (not cost-based) resolution, its 3-provider scope, and
the portable `effort:` frontmatter it also resolves into a thinking level.

---

## Always-on token surface pass — 2026-08-28

Closeout measurement for the always-on token surface umbrella, which opened on a 48-character Pi
prompt costing 16,369 input tokens (swe-workbench ≈ 10,922, 67%). All three child tracks — budget
+ compress always-on descriptions, instrument per-dispatch preload cost, replace the `bin/README.md`
Pi splice — shipped by `836a723`. This section re-attributes the 16,369 baseline against the
actually-landed compression, in place of the umbrella's opening projection. Measured at `836a723`,
4.0 chars/token (the same rate the opening measurement used), via
`python3 scripts/compress-descriptions.py --report` / `--agents --report`, and a Node one-liner
importing `binScriptsSection()` / `toolVocabSection()` from `pi/extensions/`.

| Component | Baseline | Now | Δ tokens |
|---|---|---|---|
| 60 skill `description:` fields | 25,474 ch / 6,368 tok | 20,436 ch / 5,109 tok | **−1,259** |
| `bin/` listing spliced into Pi | 8,210 ch / 2,052 tok | 1,210 ch / 303 tok | **−1,749** |
| 22 agent `description:` fields | 6,150 ch / 1,537 tok | 6,087 ch / 1,522 tok | −15 |
| `tool-vocab` incl. `skillLegendSection` | ~3,860 ch / 965 tok | 3,568 ch / 892 tok | −73 |
| **swe-workbench Pi subtotal** | **10,922 tok** | **7,826 tok** | **−3,096 (−28%)** |
| Pi cold start, 48-char prompt | 16,369 tok | **~13,273 tok** (derived) | **−19%** |
| Claude Code always-on (skills + agents) | 7,905 tok | **6,631 tok** | **−16%** |

Two honesty notes on the numbers above:

- The Pi cold-start figure is **derived** (baseline minus measured component deltas), not a fresh
  live Pi measurement — `hooks/bash_guard.sh` blocks a nested non-interactive `pi` session by
  design.
- `skillLegendSection` turned out to live *inside* `toolVocabSection`
  (`pi/extensions/tool-vocab.ts:120`), so the opening measurement's two separate rows
  (636 + 329 tok) are one row now. The baseline above is combined accordingly.

**The shortfall vs. the opening projection (~10,900–11,600, −29–34%) is real but was a deliberate
choice, not a failure.** The projection assumed a prototype "Rule B" compression (−71% on skill
descriptions). The description-compression track's hand review found that optimizer had gutted
load-bearing `Auto-load when …` trigger clauses and the agents' `Invoke when X, not Y`
disambiguation, and restored most of it — landing −20% instead. This is exactly what risk R2
(below) predicted.

Track C's dispatch-prefix pool is now measured for the first time — see `docs/dispatch-ledger.md`:
22 agents, 222,950 agent-body chars vs. 589,781 preload chars = **72.6% preload share**, ~147,445
estimated preload tokens. Worst offenders: `swe-workbench:senior-engineer` 90.8%,
`swe-workbench:architect` 89.7%, `swe-workbench:reviewer` 86.9%.

### Risk dispositions

| # | Risk | Disposition |
|---|---|---|
| R1 | Dispatch prefix caches well → Track C premise collapses | **OPEN** — needs a human-run cache probe (`scripts/preload-probe.mjs cache`). Gates all further Track-C work; tracked in a filed follow-up issue. |
| R2 | Suite can't survive target compression | **Materialized as predicted.** Response applied: budget set to the largest value passing with zero exemptions; `tests/skill_sibling_sets.txt` unchanged by the compression. |
| R3 | Description length isn't what's billed | **Not triggered.** Startup fell by ≈ the sum of Track A's and Track B's measured component cuts — attribution holds. |
| R4 | Bare-id `bin/` listing degrades Pi behavior | **No signal observed.** `CAPABILITY_ROWS` still holds exactly one entry (`swe-workbench-lsp`). |
| R5 | Agent-description compression regresses routing, no detector | **Response executed.** `tests/test_agent_triggers.py` and its 69 fixtures landed before any agent-description compression. |

### Governance gap (recorded, not fixed)

Track A's ratchets are live in `scripts/validate.py`: `SKILL_DESCRIPTION_BUDGET_CHARS = 20609`,
`AGENT_DESCRIPTION_BUDGET_CHARS = 6087`, `PER_SKILL_DESCRIPTION_CAP_CHARS = 900`, plus
`dispatch-ledger.mjs --check` wired into CI. But `binScriptsSection` (303 tok) and
`toolVocabSection` (892 tok) are bounded by nothing — no char or token assertion exists in
`tests/test_bin_scripts.py` or `tests/test_pi_extension.py`. `tool-vocab` is the second-largest
swe-workbench Pi contributor and can grow unbounded, which is the exact failure mode the umbrella
opened with (ratchet machinery pointed at the wrong surface). Out of scope for this pass by
deliberate choice; a candidate for a future ratchet issue.

---

## Re-tier pass — 2026-12-30 (#837)

Per-agent re-audit of all 24 agents against the current model generation. The earlier `model:`
and `effort:` values were chosen on older models, and vendor guidance for the current Sonnet is
to start at `medium` and raise it only when that is not enough
([effort guidance](https://platform.claude.com/docs/en/build-with-claude/effort)). Every agent
now runs at `high`; one agent moves tier. These choices are reasoned, not benchmarked.

Rule applied: a `sonnet` agent drops from `xhigh` to `high` when a test gate, verifier or later
review catches its misses, or its output is advisory. An `opus` agent stays at `high` because its
misses are silent. A `haiku` agent stays at `high` because its work is knowledge work that is
already cheap.

| Agent | Model | Effort | Keep/bump rationale |
|---|---|---|---|
| accessibility-auditor | sonnet | high | Keep tier: advisory findings against a fixed WCAG catalog |
| alignment-assessor | sonnet | high | Keep tier: advisory; a person decides what to do about drift |
| architect | opus | high | Keep tier: a wrong constraint in a published ADR becomes precedent with no downstream gate |
| auditor | sonnet | high | Keep tier: advisory breadth sweep; top findings can be fanned out for a deeper pass |
| code-impl | sonnet | high | Keep tier: every change passes Verify and Review before it lands |
| conflict-resolver | sonnet | high | Keep tier: a recommendation the user accepts or rejects, then verified |
| contributor-auditor | sonnet | high | Keep tier: advisory triage that never posts to the PR |
| debugger | sonnet | high | Keep tier: the regression test must fail before the fix and pass after |
| dependency-auditor | haiku | high | Keep: tabular report extracted from manifests |
| e2e-test-verifier | haiku | high | Keep: runs specs and reports the result |
| e2e-test-writer | sonnet | high | Keep tier: the verifier runs every spec afterwards |
| migrator | opus | high | Keep tier: an irreversible phase with self-authored advance gates fails silently |
| peer-reviewer | opus | high | Bump from sonnet: the last automated gate, so a miss ships |
| performance-tuner | sonnet | high | Keep tier: advisory, starting from profiling evidence |
| product-designer | sonnet | high | Keep tier: advisory heuristic checklist |
| product-manager | haiku | high | Keep: structured issue from a template, previewed before filing |
| redundancy-assessor | sonnet | high | Keep tier: never removes a file itself; ambiguity escalates |
| refactorer | sonnet | high | Keep tier: tests stay green between steps or the step is reverted |
| reviewer | sonnet | high | Keep tier: the opus peer review runs after it |
| security-auditor | opus | high | Keep tier: a missed exploit reads as a clearance |
| senior-engineer | opus | high | Keep tier: escalation target whose trade-off analysis nothing else can check |
| tech-writer | haiku | high | Keep: document from template and inputs |
| test-reviewer | sonnet | high | Keep tier: advisory, enumerable categories |
| test-writer | haiku | high | Keep: tests generated from a behavioural spec |

Final mix: 5 `opus`, 14 `sonnet`, 5 `haiku`.

**Cost of the bump.** `swe-workbench:peer-reviewer` costs more per token on `opus` than on
`sonnet`, except on Z.AI, where both tiers share a model and only thinking deepens. Unlike the four
protected opus agents, its effort still drops one step under the Pi `economy` dispatch profile.

**Z.AI under `economy`.** With `sonnet` agents now declaring `high`, `economy` lowers them to
`medium`, so Z.AI's `sonnet` table maps `medium` to real `high` to keep them off `low`.
