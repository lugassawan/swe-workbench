# Plugin platform decisions — hooks.json wiring

## Opt-in context-mode approval

Claude Code users on macOS or Linux can opt in to a conservative plan-mode
`PermissionRequest` hook for `mcp__plugin_context-mode_context-mode__ctx_execute`.
It is disabled by default. Start Claude Code with:

```sh
SWE_WORKBENCH_CONTEXT_MODE_READONLY=1 claude
```

To disable it, unset the variable and restart Claude Code. No settings are edited.
The hook needs Python 3.8 or newer and an installed context-mode server. It only grants
foreground shell requests in plan mode, with known input fields and syntax.
Pi does not use this Claude Code permission hook.

### Approved example

```sh
/usr/bin/head -c 32 notes.txt
```

Only `/usr/bin/head -c N FILE` or `/usr/bin/head -cN FILE`, literal `echo`,
and `cd` with one absolute path qualify. The byte count must be 1–65,536 with
no leading zero; head takes exactly one printable ASCII filename of at most
1,024 bytes. Filenames starting `-` or `+` must be written as `./-name` or
`./+name`. Directory paths must also be printable ASCII and at most 1,024 bytes.
Echo accepts at most 64 arguments, none beginning `-` or containing a backslash.

At most eight commands may appear in a request. The hook sums the byte counts
of all head commands and UTF-8 output sizes of all echo commands, including
all branches and pipeline stages, and grants only if the total is at most
65,536 bytes. This bounds ordinary stdout under the trusted-tool assumptions
below; it is not a combined stdout/stderr, process-memory, or execution-time
limit. Unsupported commands (including bare `head`, `grep`, `sed`, `tail`, and
`ls`), options, globbing, redirects, substitutions, background commands, and
uncertain syntax receive no grant. Another permission or hook can still authorize
the call.

**Security boundary:** enabling this feature permits reads of any file accessible
to the process, including credentials, private files, and symlink targets outside
the workspace. It is not a sandbox or confidentiality filter. It assumes the
context-mode runtime, shell and startup configuration, inherited environment,
Python, shell builtins, and exact system binaries are trusted. Context-mode may
write its own temporary files or index output; reads may have filesystem effects.
Stderr, shell startup behavior, process memory, and response serialization are
not bounded by this hook. FIFOs, devices, and network filesystems can block or
have side effects. Do not enable this when those risks, assumptions, or
unrestricted file reads are unsafe.

Rulings on `hooks/hooks.json` wiring and what its entries may carry. Recorded here so
they don't have to be re-litigated. Sibling rulings live in the other topic docs (indexed in
`docs/README.md`).

## 1. Hook `if` conditions — considered, not adopted

`.claude-plugin/schemas/plugin.schema.json` defines the command-hook object as `{type, command,
if, shell, timeout, statusMessage, once, async, asyncRewake}`. `if` is documented as *"Permission
rule syntax to filter when this hook runs (e.g. `Bash(git *)`). Only runs if the tool call matches
the pattern."* — it filters a tool-call payload against a pattern; it is not a general-purpose
guard.

Applied to every entry in `hooks/hooks.json`, no `if` buys anything:

| Hook | Event | Why `if` buys nothing |
|---|---|---|
| `bash_guard.sh` | `PreToolUse` / `Bash` | `Bash(*)` is exactly redundant with `matcher` |
| `skill_usage_record.sh` | `PreToolUse` / `Skill` | `Skill(*)` is exactly redundant with `matcher` |
| `worktree_permission_grant.sh` | `PreToolUse` / `Read\|Edit\|Write` | Worktree root is runtime-resolved, not a static path rule |
| `peer_isolation_guard.py` | `PreToolUse` / `Read\|Grep\|Glob\|Bash\|Skill` | Only the calling agent decides, and `if` cannot match `agent_type` |
| `secret_guard.py` | `PreToolUse` / `Write\|Edit` | Same as `worktree_permission_grant.sh` — no static pattern captures "contains a credential" |
| `handoff_guard.py` | `PreToolUse` / `Bash\|Edit\|Write` | Lease ownership is runtime-resolved per worktree, not a static path/pattern rule |
| `rtk_worktree_guard.sh` | `PreToolUse` / `Bash` | The decision depends on `rtk rewrite`'s runtime answer for the exact command and on a per-session marker; `Bash(git *)` would miss `ls && git status` and `FOO=1 git status` |
| `rtk_worktree_guard.sh` | `PostToolUse` / `EnterWorktree\|ExitWorktree` | Marker bookkeeping on a tool-name matcher; there is no command to filter on |
| `skill_autoload_hint.sh` | `PostToolUse` / `Read\|Edit\|Write` | Would need every extension enumerated; a miss silently loses the hint |
| `skill_usage_flush.sh` | `SubagentStop` | No tool call to match against — inert at best, disabling at worst |
| `workflow_resume_hint.sh` ×3 | `SessionStart` | Same — lifecycle events carry no tool call |
| `memory_hint.sh` ×3 | `SessionStart` | Same — lifecycle events carry no tool call |

## Peer reviewer isolation

`peer_isolation_guard.py` acts only when `agent_type` is the peer reviewer, with or without the
plugin prefix. It denies project memory, agent memory, session transcripts, plans, the user
`CLAUDE.md`, the `swe-workbench` memory store and command, and the `swe-workbench:memory`
skill. Saved tool output under `projects/<project>/<session>/tool-results/` stays readable.

This prevents bias and is not a security boundary: Bash matching only catches the usual
spellings. Pi has no equivalent hook, so there the peer is only started without project
instructions (`--no-context-files`; durable background tasks load none) and told what to leave
alone.

## Prepared cleanup capability

When a foreign receiver owns the primary-worktree lease, the handoff adapters recognize only
`swe-workbench-cleanup-merged execute --request <uuid> --as <harness>
--session-ref-env <fixed-harness-env> | swe-workbench-result-check swb.cleanup-merged/1`.
This is an inert command-shape check, not cleanup authorization: the prepared request and runtime
revalidate the sealed target and resource authority. The command cannot change the foreign lease or
select a target after preparation; flags, reordered arguments, shell operators, substitutions,
redirections, and unchecked output remain subject to the ordinary handoff decision.

**Ruling: no `hooks.json` entry may carry an `if` key**, enforced by
`scripts/validate.py:check_hooks_json()`. This is strictly stronger than the two security
controls (`bash_guard.sh`, `secret_guard.py`) that originally motivated the question — every entry
in the table above hits the same failure mode: `if` is one more predicate that can silently
disable a hook (a miss reads as "hook chose not to fire," not as an error) for zero filtering
benefit over what `matcher` already provides or what the script can check for itself at runtime.
