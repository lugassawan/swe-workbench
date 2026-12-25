# Plugin platform decisions — the task subagent dispatcher

Rulings on `task`, the first-party subagent dispatcher (`pi/extensions/subagent.ts`):
why it exists alongside the `pi-subagents` package, its recursion guards, the
model-dispatch policy it enforces, and the opt-in durable engine. Recorded here so they don't have to be re-litigated.
Sibling rulings live in the other topic docs (indexed in
`docs/README.md`).

## 1. `task` — a first-party subagent dispatcher, not a fork of `pi-subagents`

This plugin needed a way to dispatch any of its `agents/*.md` definitions (`swe-workbench:reviewer`,
etc.) as a nested Pi session, preserving each agent's declared `tools`, preloaded `skills:` content,
and (when declared) a model matched to its `model:` tier. `pi/extensions/subagent.ts` registers a
`task` tool that does exactly this, composing an agent's body plus its preloaded skills into a
system prompt and running it as a real child `pi -p` process via `pi.exec()`.

**swe-workbench does not own a general subagent runtime.** The `pi-subagents` package is the
supported route for generic delegation on Pi — chains, parallel fan-out, async runs, forked
context, resume/status. `task` is not a competitor to that package or a wrapper around it; it
exists for one narrower, structural reason: `pi-subagents`' `skills:` field only makes a skill
*available* to a dispatched agent (an XML manifest the agent can `read` on demand), it never
preloads a skill's body into the child's context — verified directly against that package's
published source (`src/agents/skills.ts`'s `buildSkillInjection`, used by every real dispatch path
in it). This repo's `agents/*.md` convention requires preload (`docs/skill-preload.md`) — every
one of the 22 agents carries a `skills:` block, several with a dozen or more entries a dispatched
agent is expected to already have in context on turn one, not fetch on demand. `pi-subagents`
being installed alongside `task` is expected and fine; the two solve different problems.

**Recursion guard: `--exclude-tools task,subagent` on the child's argv, not a depth env var.**
Verified against the installed SDK's `agent-session.js`: an excluded tool is never added to the
child's tool registry at construction time, so nothing running inside that child session can
resurrect it — an out-of-band, unforgeable control, unlike an env var the child's own `bash` tool
could unset. `subagent` (that package's own tool name) is excluded defensively alongside `task`
in case both are installed together. This was confirmed live, not just read from source: a
zero-model-call probe (a `session_start` handler calling `getActiveTools()` then `shutdown()`
before any prompt is sent, run through the real `pi` binary) showed a registered tool present in
the active set with no `--exclude-tools` and absent with it — see
`tests/test_pi_contract.py::test_exclude_tools_structurally_prevents_task_tool_activation`.

**`ask_user_question` is granted to every dispatched agent, deliberately, even though it always
fails.** Every child runs in `-p`/`--no-session` print mode, where `ctx.hasUI` is `false` — so a
call to `ask_user_question` always throws `"...requires an interactive UI..."`
(`pi/extensions/ask-user.ts`). Granting it anyway is intentional: the thrown message is the point.
It gives a dispatched agent a named way to signal "I hit a decision only a human can make" and get
a clear, actionable rejection back — steering it to stop and report the blocker in its final
response — instead of either silently guessing (no signal at all) or the tool being simply absent
from its vocabulary. Costs nothing beyond one line in the `--tools` allowlist.

**Bash-escape-hatch recursion gap: closed via `hooks/bash_guard.sh`, not this dispatcher.**
`--exclude-tools task,subagent` blocks recursion only through the `task`/`subagent` tool-call
surface. An agent granted `Bash` (20 of the 22 `agents/*.md` definitions — the large majority of
real dispatches, not an edge case) could still shell out to `pi -p ...` directly inside a dispatched
child, which spawns a fresh child session with `task` re-registered and no `--exclude-tools` at
all — no argv flag on that child prevented a further, unbounded level of recursion this way.
Closed in `hooks/bash_guard.sh`, which now blocks a segment-scoped `pi ... -p`/`--print` invocation
(one command segment must carry both a `pi` command token and a `-p`/`--print` flag, so everyday
commands like `git log -p && pi list` stay allowed) — reusing this already-audited boundary instead
of adding a new one, since every dispatched agent's `bash` tool call already routes through it
(`pi/extensions/guards.ts` registers it as a Pi `tool_call` guard unconditionally, and
`hooks/hooks.json` wires the same script as `PreToolUse:Bash` in Claude Code). `pi.exec()` inside
this dispatcher is unaffected — it is not a `bash` tool call, so the real dispatch path never
touches this guard. Non-recursive `pi` subcommands (`pi --version`, `pi list`, `pi auth check`)
stay allowed.

**Model-dispatch policy: an agent's `model: haiku|sonnet|opus` tier plus its `effort:
low|medium|high|xhigh|max` frontmatter resolve to an exact model id and effective thinking level,
from a table hardcoded in `pi/extensions/model-policy.ts`.** An earlier iteration of this decision
cut model-tier mapping entirely, on the grounds that a project-committed `.pi/settings.json`
reading a `modelTiers` block would be a real exfiltration primitive — redirecting subagent traffic
to an attacker-chosen provider/endpoint via a config surface outside normal code review. That
concern is real, but it is a property of *where the mapping lives and what it can point at*, not
of model-dispatch mapping itself, and the actual implementation avoids it entirely:

- The table (`MODEL_POLICY`) is code shipped in this plugin's own reviewed source tree
  (`pi/extensions/`) — the same trust boundary as every guard script path and tool-token mapping
  already hardcoded elsewhere in this file group, not an independently-editable runtime settings
  file. There is no runtime, user-global, or project-local override surface for it.
- Resolution is scoped to `ctx.model.provider` — whichever provider the parent session is already
  on — and only ever selects among `ctx.scopedModels` (when the session is scoped via
  `--models`/`enabledModels`) or, when unscoped, `ctx.modelRegistry.getAvailable()` results
  (models the user has already configured credentials for). It never introduces a new provider,
  baseUrl, or apiKey; a stale or missing table entry, or a tier/effort the table has no row for,
  degrades to the parent's own current model and thinking level unchanged, never to something
  else.
- Matching is **exact id equality** against the candidate pool, not a substring or shortest-match
  heuristic. An earlier version of this design matched by substring against `Model.id` (e.g.
  `"opus"` matches `claude-opus-5-5`) to survive routine model-id version bumps without an edit here
  — but substring matching alone is ambiguous: the bundled Anthropic catalog carries dated/versioned
  siblings of a bare flagship id (`claude-opus-4-5`, `claude-opus-4-5-20251101`, `claude-opus-4-6`...
  alongside `claude-opus-5` and `claude-opus-5-5`, all containing `"opus"`), in catalog order rather than recency order,
  so a plain first-match would silently resolve to a stale snapshot. A shortest-match tiebreak
  patched that specific ambiguity, but it was still a heuristic riding on the assumption that the
  intended id is always the shortest match — a catalog reshuffle, a new sibling id, or a provider
  shipping a shorter-named model could silently re-point a tier at the wrong model, with no
  signal. Exact id equality removes the heuristic entirely: `MODEL_POLICY` names precisely which id
  each (provider, tier) cell resolves to, and a name no longer present in the candidate pool is a
  `model-unavailable` fallback — loud (a structured reason, a UI warning when available, and a
  `[swe-workbench] …` line in the tool result content even headless) rather than a silent
  wrong-model resolution. This strengthens the trust boundary above rather than weakening it: the
  set of models `task` can ever dispatch to is now a fixed, reviewable list of exact ids, not
  whatever a substring happens to match in the parent's authenticated catalog at run time.
- Reasoning depth is resolved the same way, not left to the parent session's own `--thinking`
  setting: each (provider, tier) cell also carries an exhaustive portable-effort ->
  effective-thinking-level map. For `anthropic` and `openai-codex` this is the identity (portable
  effort passes straight through); for `zai`, `glm-5.3` serves both the `opus` and `sonnet` tier,
  so the map is biased toward the deeper of its three real rungs (`low`/`high`/`max`) for `opus`
  and toward the shallower ones for `sonnet` — including a deliberate `sonnet.max -> high` cap
  rather than a plain clamp, so `opus` stays strictly deeper than `sonnet` even under the Full
  dispatch profile's forced portable `max` (`pi/extensions/dispatch-profile.ts`). Z.AI's `haiku`
  tier is a distinct model (`glm-5.3-flash`) free of that depth-separation constraint, so it
  emits the nearest real rung like every other provider below. See `docs/cost-tiers.md`'s "On the
  Pi Coding Agent" section for the full matrix and the Z.AI real-rung bias note (verified, not
  reimplemented, against the bundled SDK's own `getSupportedThinkingLevels`/`clampThinkingLevel`
  in `tests/test_pi_contract.py`, which fails loudly if a future catalog bump drops Z.AI's real
  `thinkingLevelMap` again), and the four fallback reasons.
- The `google` row: provider `google` (`GEMINI_API_KEY`; pi removed built-in Gemini CLI /
  Antigravity logins upstream in 0.71.0 — no `google-antigravity` on supported pins;
  `google-vertex` out of scope until a real Vertex-parent dispatch). Ids: newest numeric id in
  the repo pin (kept aligned with the runtime host), never `-latest`. The package's current peer
  floor is `>=1.11.0 <2` (`package.json`'s `peerDependencies`) — the pin this file group's catalog
  ratchet goldens (below) were captured against; an earlier `>=0.86.1` floor was separately
  load-bearing for enabling `gemini-3.8-flash` while that id was still unreleased upstream.
  Distinct model per tier → tables emit the nearest *real* rung, ≡ the SDK clamp's resolution;
  tests pin that equivalence per cell.
- The `antigravity` row is a distinct `SupportedProvider` entry from `google` — it represents a Pi
  session dispatched from the separate Antigravity product context, not a `google` login variant
  (that unrelated, already-removed `google-antigravity` login method is the bullet above). It has
  no provider-data catalog of its own in the pinned `@earendil-works/pi-ai` package: it is backed
  by the same `google.json` catalog `google` reads, and shares `google`'s row — one `GEMINI_TIERS`
  definition in `pi/extensions/model-policy.ts`, overridable per tier if the two ever need to
  diverge. The catalog-ratchet goldens (below) record this provenance explicitly as
  `catalogSource: "google"` on the `antigravity` fixture, rather than silently treating it as an
  independent source that happens to agree today.

`tests/test_pi_contract.py::test_model_tiers_are_inventoried`, its `EFFORTS` counterpart, and an
exhaustiveness check over `MODEL_POLICY`'s 5 providers x 3 tiers x 5 efforts ratchet the tier and
effort vocabulary against the live `agents/*.md` inventory, the same pattern `docs/ci-validation.md` §1 already uses for
tool tokens and skill ids — plus a pinned-catalog test asserting every cell's exact model id
actually exists in the bundled Pi SDK's provider data.

**Catalog ratchet: an exact-id pin that goes stale is a silent problem; a catalog change that
goes unacknowledged shouldn't be.** The pinned-catalog test above only ever asserted that
`MODEL_POLICY`'s *current* ids still exist — structurally blind to a newer sibling appearing
alongside them, so a dependency bump could ship a whole new model generation with zero signal.
`tests/test_pi_contract.py` additionally normalizes every chat model (not only the ones
`MODEL_POLICY` currently selects) from each of the four pinned provider-data files into one
committed golden fixture per logical provider under `tests/fixtures/pi_model_catalog/` (five
fixtures for five logical providers — `google` and `antigravity` both normalize from
`google.json`, recorded via each fixture's own `catalogSource` field). Any add, remove, or
policy-relevant metadata change in the pinned catalog fails that test with a provider-scoped
added/removed/changed-id diff. The test never writes the fixture itself — acknowledging a real
upstream catalog change means a human edits the committed fixture as a reviewed source change,
the same review gate as any other `pi/extensions/` edit, never an automatic rewrite and never a
runtime "pick the newest" heuristic. `MODEL_POLICY` itself is untouched by a catalog addition
until a human re-points a tier — the ratchet's whole purpose is to make that re-pointing decision
visible, not to make it automatically. The existence check this ratchet accompanies also requires
**every** configured fallback alternative (not just one) to exist in the pinned catalog, so a
stale secondary id can never hide behind a still-valid primary.

**Preloaded skills state their own resolvable directory.** A skill's body sometimes points at its
own `examples/` subdirectory ("see `examples/` for a worked implementation..." —
`swe-workbench:principle-solid`, `swe-workbench:principle-ddd`, etc.) without stating a path a
reader could actually resolve. `composeSystemPrompt` now prepends each preloaded skill's absolute
on-disk directory to its section header — not inlining `examples/` content (that stays on-demand,
fetched by the dispatched agent's own `read` tool if it decides the pointer is relevant), just
making the pointer resolvable instead of dead.

## Dispatch profiles

Pi users select the user-global subagent profile with `/swe-workbench-profile economy`,
`/swe-workbench-profile balanced`, or `/swe-workbench-profile full`. The closed enum is stored in
`~/.pi/agent/swe-workbench/dispatch-profile.json`; it is not repository configuration. On the
first interactive child dispatch Pi saves the selection, starts no child, and asks the parent to
re-evaluate the dispatch. In headless use, select a profile first with the command.

| Profile | Dispatch behavior |
| --- | --- |
| Economy | Parent implements work below the existing delegated-implementation gate. Reviewer dispatches use their four core preloads; other reviewer skills remain available by `read`ing their listed `SKILL.md`. Routine effort is reduced one step. |
| Balanced | Declared effort and complete skill preloads, with a 16k success-output cap. |
| Full | Complete preloads and `max` effective effort for known declared levels. |

Profiles never select a provider or exact model ID: exact-ID model-policy resolution remains the
only model authority. Economy never suppresses command-mandated consultations, specialist risk
triggers, verification, or independent review. Protected agents (`swe-workbench:architect`, `swe-workbench:migrator`,
`swe-workbench:security-auditor`, and `swe-workbench:senior-engineer`) keep their declared effort and complete preloads.

An Economy child may request exactly one semantic full-preload retry by ending with an approved
`SWB_FULL_PRELOAD_RETRY:` marker. Approved reasons are `missing-domain-guidance`,
`cross-domain-ambiguity`, and `output-contract-conflict`. Successful child output is bounded by
profile and overflow may be kept in a private temporary `0600` artifact; if artifact creation
fails, the bounded head/tail response still succeeds. Artifacts are retained only for the active
Pi session (up to eight) and are deleted at session shutdown. Dispatch details contain local metadata such as
profile, effort, aggregate usage, and truncation state; they never include prompts, code,
credentials, repository paths, or remote telemetry.

## 3. Durable dispatch on Pi Durable — opt-in, **deferred** as the default

**Ruling: DEFER.** `task` keeps the `pi -p` child from §1 as its default. A second engine built on
`@earendil-works/pi-durable` sits behind `SWE_WORKBENCH_PI_DURABLE=1`; any other value leaves the
default path, its argv and its tool schema as they were. The polarity is the opposite of
`SWE_WORKBENCH_PI_TOOLS`, which is set to `0` to turn tools off (and then removes this surface too).

### Enabling it

The engine needs Node 22.19 or newer and exactly `@earendil-works/pi-durable@1.11.0`, resolvable
from the installed package. For a package installed under the default agent directory:

```
npm install --prefix ~/.pi/agent @earendil-works/pi-durable@1.11.0
```

Do not run `npm install` inside the package itself. It is a devDependency there, so `--omit=dev`
installs nothing, and without that flag npm adds physical copies of packages Pi already provides.
For a local-path or project install, or a custom `PI_CODING_AGENT_DIR`, install it in any
directory above the package instead. If the package is absent or another version, `task` fails
with an error naming it. It never falls back to the default engine silently. Dependabot ignores
it, so the pin is bumped by hand.

### What it adds

- Each dispatch is a durable task owning a child conversation. Parallel calls share one owner, and
  Esc during a `task` call aborts every foreground task of the session.
- `background: true` returns a task id at once. It has no time or turn limit. A headless run
  refuses it, because the run ends with the prompt. `task_status` lists, fetches and cancels
  tasks. When one settles, a message names the task and its state, never the child's text: Pi
  hands such a message to the model with the user's authority.
- `/swe-workbench-tasks [list | cancel <id> | cancel all]` lets the user see and stop tasks without
  going through the model.
- Unfinished tasks resume when the same session next opens its storage, after a crash, a quit or a
  session switch, and a message lists them. `read`, `grep`, `find` and `ls` rerun; `bash`, `write`
  and `edit` do not rerun and report `interrupted`. A resumed foreground task gets a new 15-minute
  limit. A task that finished just before the process ended is not announced, but `task_status`
  still lists it.
- Taken together: a background task is an unattended agent with `bash`, `write` and `edit`. Esc
  does not stop it, quitting only pauses it, and it runs until it finishes or is cancelled.
  Esc also does not reach a resumed foreground task unless a `task` call is in flight.

### What it preserves

The child receives the same composed prompt (so the same skill preload), the same model and effort
from `resolveTargetDispatch`, and the same dispatch profile, output cap and overflow artifacts. Its
tools are an allowlist, so `task`, `subagent`, `task_status` and the memory tools cannot appear.
`bash_guard.sh` still blocks a nested `pi -p`.

### Storage

- **Key:** the Pi session id when it is a safe path segment, otherwise its SHA-256, under
  `<agent dir>/swe-workbench/durable/<key>/` in a `0700` directory. A session with no session file
  uses memory storage and cannot resume.
- **Orphans:** swept at session start, only while the flag is on. A store goes when its session file
  is gone, its pi-durable version differs, it has not been opened for 14 days, or it has had no
  metadata for a day. A store with a live lock is never touched. The current session's store is
  kept, but its contents are discarded if another pi-durable version wrote them. Turning the flag off leaves the
  stores in place; delete the `durable/` directory by hand.
- **One writer:** pi-durable does no cross-process locking, so a lock file does. A live holder is a
  hard error. A lock is reclaimed when it names this host and a pid that no longer exists, or has
  had no readable holder for a minute. A reused pid or a changed hostname leaves a lock that has to
  be deleted by hand; the error names its path, and such a store is never swept.

### What it costs

- **Other extensions' gates do not see the child's tool calls.** Durable tool calls never emit Pi's
  `tool_call` or `tool_result` events. This package re-applies its security guards and handoff
  ownership gate by wrapping `bash`, `write` and `edit`. A permission or sandbox extension the user
  installed is not applied, and neither are this package's skill-autoload hints. pi-durable has its
  own `beforeTool` hook, but it is not Pi's event.
- **The plan-phase block is stricter.** It applies when the dispatch prompt carries the plan marker.
  A `pi -p` child is headless and never arms plan phase.
- **Different shell and model settings.** The child ignores the user's `shellPath`,
  `shellCommandPrefix`, retry and compaction settings, and its `bash` gets no `PI_SESSION_ID`,
  `PI_PROVIDER` or `PI_MODEL`.
- **No process isolation.** A child that crashes the runtime or exhausts memory takes the parent
  with it.
- **Less context.** The child gets only the composed agent prompt: no Pi base system prompt, no
  `AGENTS.md` or other context files, no swe-workbench preamble.
- **Data at rest.** Prompts, transcripts and tool results, including anything the child read, are
  written to disk. The default path persists none of that. A smoke run left about 2.3 MB after
  seven `swe-workbench:reviewer` dispatches.
- The handoff gate checks the parent's session id, since the child acts on its behalf.
- Background dispatches get no full-preload retry. A resumed foreground one was still told it may
  ask, so its result can be a bare `SWB_FULL_PRELOAD_RETRY:` line; dispatch it again.
- Usage of background and resumed tasks is not added to the parent's cost totals.
- `grep`, `find` and `ls` are the host's own tool factories, with the host's `rg` and `fd` needs.

Model requests go through Pi's model registry, so the engine holds no credential and none of its
own reaches storage. The child's `bash` inherits the environment, so a secret it prints is stored
with the rest of the transcript.

### What was exercised

- Automated tests with pi-ai's faux provider, including a `SIGKILL` of the parent followed by a
  resume.
- A real Pi 1.7.0 host (not repeated on later pins) with a scripted model, against a packaged install: foreground, the guard
  block inside a child, background and its notice, abort during a parallel fan-out, `kill -9`
  followed by `--continue`, the `/swe-workbench-tasks` command and the headless refusal.
- A real provider (`anthropic/claude-haiku-5-5`): foreground, background, and `kill -9` then resume.
  The resumed parent kept working although its original `task` call had no result.
- The same scripted model in the interactive terminal UI: Esc aborted two parallel foreground
  tasks and left a background task to finish. A background task also ran for 16 minutes while the
  parent kept working.
- Not exercised: providers other than the one above, and a real model in the interactive UI.

### Why defer, and what would change it

pi-durable's README opens with "Experimental. The API changes without notice between releases."
Eight of the fifteen releases from 1.0.0 to 1.7.0 (2026-10-01 to 2026-11-27) list breaking changes,
hence the exact pin. Make it the default only when all of these hold:

1. pi-durable drops the experimental label, or the engine ships inside `pi-coding-agent`.
2. Two consecutive minor releases list no breaking changes.
3. A durable child's tool calls reach Pi's `tool_call` handlers, so every installed gate applies.
4. A durable child can be given the same context as a `pi -p` child.
5. The data-at-rest cost has an accepted retention policy.

Not evaluated: `pi-coding-agent`'s own `createAgentSession` can run a child session in-process with
extensions loaded. Compare it against these criteria before adopting pi-durable.
