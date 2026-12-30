# Environment variables

Every environment variable you can set to change how the plugin behaves, plus the ones it reads
from its host. Variables that scripts only pass to their own child processes are left out, as are
standard ones such as `HOME` and `PATH`.

`tests/test_env_var_docs.py` keeps this page in step with the code. Every `SWE_WORKBENCH_*` and
`SWB_*` name used in `agents/`, `bin/`, `commands/`, `hooks/`, `pi/`, `scripts/`, `shared/`,
`skills/` or `.github/workflows/` must have a table row or an entry under
[Names that are not settings](#names-that-are-not-settings), and every such name on this page must
still be used there. The test checks names only: defaults, effects and variables without those
prefixes are maintained by hand.

## Runtime settings

Set these to change plugin behavior.

### Pi adapter

| Variable | Default | Values | Effect | Details |
|---|---|---|---|---|
| `SWE_WORKBENCH_PI_TOOLS` | on | `0` turns off; anything else leaves it on | `0` stops the plugin registering its Pi tools (`ask_user_question`, `task`, `memory_record`, `submit_plan`, and the durable engine's `task_status` and `/tasks`). The plan-phase gate stays active, so with `submit_plan` gone, leave a plan phase by switching model or session. | [task-dispatch](task-dispatch.md#3-durable-dispatch-on-pi-durable--opt-in-deferred-as-the-default) |
| `SWE_WORKBENCH_PI_DURABLE` | off | exactly `1` | Runs `task` dispatches on the durable engine. Needs `@earendil-works/pi-durable` at the pinned version; `task` fails with an error rather than falling back. No effect when `SWE_WORKBENCH_PI_TOOLS` is `0`. | [Enabling it](task-dispatch.md#enabling-it) |
| `PI_CODING_AGENT_DIR` | `~/.pi/agent` | absolute path, or one starting with `~` | Pi's agent directory. The adapter keeps its dispatch profile and durable storage under `swe-workbench/` there. A relative path is ignored. | [Storage](task-dispatch.md#storage) |

### Hooks and guards

| Variable | Default | Values | Effect | Details |
|---|---|---|---|---|
| `SWE_WORKBENCH_RTK_WORKTREE_GUARD` | `1` | `0` turns off; anything else leaves it on | The hook that keeps RTK command rewriting from clashing with Claude Code's worktree isolation guard. | [cross-harness](cross-harness.md) |
| `SWE_WORKBENCH_CONTEXT_MODE_READONLY` | off | exactly `1`; macOS and Linux only | Claude Code only. When Claude Code would prompt, approves context-mode's `ctx_search` and `ctx_stats`, and read-only `ctx_execute` requests: on macOS, shell and Python run in a sandbox; on Linux, only shell made of listed commands. | [Opt-in approval](hooks.md#opt-in-context-mode-approval) |
| `SWE_WORKBENCH_GUARD_GIT_BUDGET` | `3` | seconds, whole or decimal | Lowers the time the Bash guard has to scan and judge a git command before blocking it. Values under 1 become 1, 3 or more become 3, and non-numbers are ignored. | — |
| `SKILL_SWEEP_EVERY` | `50` | whole number; `0` turns off | The skill-usage hook deletes day-old buffer files on about 1 in N calls. `1` sweeps on every call; mainly a test seam. | [skill-usage telemetry](skill-usage-telemetry.md) |

### State locations

An override is used when it is non-empty; a leading `~` is expanded. Use absolute paths: a relative
one is resolved against the current directory, so each directory would get its own store.

| Variable | Default | Values | Effect | Details |
|---|---|---|---|---|
| `XDG_STATE_HOME` | `~/.local/state` | directory | Base directory for the three stores below. | — |
| `SWE_WORKBENCH_HANDOFF_STATE_DIR` | `$XDG_STATE_HOME/swe-workbench/handoff/v1` | directory | Where handoff checkpoints and leases are stored. | [State and retention](cross-harness-handoff.md#state-and-retention) |
| `SWE_WORKBENCH_MEMORY_STATE_DIR` | `$XDG_STATE_HOME/swe-workbench/memory/v1` | directory | Root of the plugin's own memory store. | [cross-harness memory](cross-harness-memory.md) |
| `SWE_WORKBENCH_CLEANUP_STATE_DIR` | `$XDG_STATE_HOME/swe-workbench/cleanup-merged/v1` | directory | Where prepared post-merge cleanup requests are stored. | [Prepared cleanup](hooks.md#prepared-cleanup-capability) |

### Timeouts and tuning

| Variable | Default | Values | Effect | Details |
|---|---|---|---|---|
| `GH_TIMEOUT_SECS` | `60` | whole seconds, 1 or more; otherwise 60 | Deadline for `gh` calls made through `swe-workbench-gh-timeout`. Has no effect if neither `timeout` nor `gtimeout` is installed. | — |
| `SYNC_TIMEOUT` | computed from the worktree's size, at most 570 | whole seconds | Watchdog for the checkout and pull in post-merge cleanup. Setting it at all counts as an override: an empty or invalid value means 90, and `0` stops the sync at once. Keep it under the caller's 600 s tool timeout. | — |
| `PULL_TIMEOUT` | `90` | whole seconds; otherwise 90 | The pull's share of the computed budget. Ignored when `SYNC_TIMEOUT` is set. | — |
| `SWB_DEAD_CODE_LSP_BIN` | `swe-workbench-lsp` beside the scanner | path to an executable | LSP helper the dead-code scan uses to verify candidates. | — |
| `TMPDIR` | `/tmp` | directory | Where the hooks and some scripts put temporary files, including the test-suite lock. Run directories and PR-review and address-feedback state stay under `/tmp` regardless. | — |

## Contributor, test-suite and CI settings

| Variable | Default | Values | Effect | Details |
|---|---|---|---|---|
| `SWE_WORKBENCH_TEST_WORKERS` | `3` | whole number; `0` or `1` runs serially; anything else aborts | Parallel workers for `scripts/test-all.sh` (`--workers` overrides it). Runs serially without `pytest-xdist`. | [CONTRIBUTING](../CONTRIBUTING.md#what-runs-where) |
| `SWE_WORKBENCH_TEST_LOCK_TIMEOUT` | `1800` | whole seconds; anything else never gives up | How long `scripts/test-all.sh` waits for another run to release its lock before giving up. | [CONTRIBUTING](../CONTRIBUTING.md#what-runs-where) |
| `SWB_REQUIRE_GH_COMPAT` | off | `1` | A missing `gh` fails the compatibility tests instead of skipping them. Also requires the minimum-version binary when `SWB_GH_MIN_BIN` is set. CI sets it. | — |
| `SWB_REQUIRE_GH_MIN` | off | `1` | A missing minimum-version `gh` fails instead of skipping. CI sets it on Linux x64. | — |
| `SWB_GH_MIN_BIN` | unset | path to a `gh` executable | The oldest supported `gh`, for the compatibility tests. | — |
| `SWB_REQUIRE_MAWK` | off | `1` | Runs the check that `awk` on `PATH` is `mawk`, which is otherwise skipped. The CI `mawk` leg sets it. | — |
| `CI` | unset | any non-empty value | `scripts/validate.py` fails, instead of warning, when it cannot verify the dispatch ledger because Node is missing or too old. The Pi tests likewise fail, instead of skipping, without Node 22 or the pinned Pi catalog. | — |
| `GITHUB_STEP_SUMMARY` | set by GitHub Actions | file path | `scripts/check-lockfile-additions.sh` also appends its new-transitive-package warnings there. | — |

The shared test environment (`tests/conftest.py`) strips `GIT_*`, `GITHUB_STEP_SUMMARY`,
`CLAUDE_CODE_SESSION_ID`, `PI_SESSION_ID`, `SWE_WORKBENCH_PI_TOOLS` and `SWE_WORKBENCH_PI_DURABLE`
from the environment it hands to subprocesses, so your shell's values of those don't change test
results. Other variables on this page are passed through.

## Read from the harness and tools

Claude Code, Pi or your git setup provides these; you don't need to set them for the plugin.

| Variable | Default | Values | Effect | Details |
|---|---|---|---|---|
| `CLAUDE_PLUGIN_ROOT` | the directory above the hook script | directory | How hooks find the plugin's own files. Pi's adapter sets it for the guards. Without it the handoff guard looks for its runtime on `PATH`, and allows the call if there is none. | — |
| `CLAUDE_PROJECT_DIR` | current directory | directory | Base for the skill-usage cache under `.claude/cache/`. | [skill-usage telemetry](skill-usage-telemetry.md) |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | directory | Where `swe-workbench-doctor` and the RTK worktree guard look for Claude Code settings. | — |
| `CLAUDE_CODE_SESSION_ID` | unset outside Claude Code | session UUID | Identifies the session for scratch cleanup and handoff ownership. | [adapters](session-scratch-adapters.md#claude-code) |
| `PI_SESSION_ID` | unset outside Pi | session id | Identifies a Pi session for scratch cleanup and handoff; its presence also marks the harness as Pi. | [adapters](session-scratch-adapters.md#pi-coding-agent) |
| `GIT_SSH_COMMAND`, `GIT_SSH` | unset | as git defines them | `swe-workbench-plan-evidence` keeps your SSH command. Without either (or `core.sshCommand`) it uses a non-interactive default. | — |

Docs also mention credentials that the plugin does not read itself: `GEMINI_API_KEY` is used by
Pi's `google` provider ([task-dispatch](task-dispatch.md)), and `GH_TOKEN` / `GITHUB_TOKEN` are
used by `gh` ([report-issue](../commands/report-issue.md)).

## Names that are not settings

These look like settings if you search the code, but setting them does nothing useful.

- `SWB_FULL_PRELOAD_RETRY`: a line an Economy-profile child agent prints to ask for one retry with
  full preloads. See [Dispatch profiles](task-dispatch.md#dispatch-profiles).
- `SWB_SESSION_SCRATCH_V1`: the version tag on the first line of a session-scratch adapter's
  descriptor. See [Descriptor format](session-scratch-adapters.md#descriptor-format).
- `SWE_WORKBENCH_RUNTIME_DIR`: `swe-workbench-sweep-residuals` sets it for its own Python child,
  overwriting any value you export.
