# Plugin platform decisions — hooks.json wiring

## Opt-in context-mode approval

Claude Code users on macOS or Linux can opt in to a `PermissionRequest` hook that
answers context-mode permission prompts for read-only calls. It is disabled by
default. Start Claude Code with:

```sh
SWE_WORKBENCH_CONTEXT_MODE_READONLY=1 claude
```

To disable it, unset the variable and restart Claude Code. No settings are edited.
The hook needs Python 3.8 or newer and an installed context-mode server. Pi does
not use this Claude Code permission hook.

The hook runs only when Claude Code is about to prompt. A call that auto mode's
classifier or a `permissions.allow` rule has already approved runs as before,
with no sandbox. Plan mode can prompt despite an allow rule.

`ctx_search` and `ctx_stats` are always approved: context-mode declares them
read-only. `ctx_doctor` is not, because it performs a repair write. What happens
to `ctx_execute` depends on the platform.

### macOS: run it in a sandbox

Where `/usr/bin/sandbox-exec` exists, the hook approves a call and rewrites it to
run under [`hooks/context_mode_readonly.sb`](../hooks/context_mode_readonly.sb).
The kernel then enforces read-only:

- No file can be written except `/dev/null`, and there is no network, including
  unix sockets.
- `osascript`, `open`, `launchctl`, `security`, `defaults`, `pbcopy`, `pbpaste`
  and setuid programs such as `ps` cannot be run. Neither can `perl`, `ruby`,
  `node`, `bun`, `deno`, `swift`, `php`, `luajit`, `pypy`, `lldb`, `julia`, `java`, `jshell`, `swift-frontend`, `pwsh`,
  `tclsh`, `wish` or `expect`, nor, from shell code,
  `python`. Other processes cannot be signalled.
- Credential files cannot be read, by any name or through a symlink: the list
  [below](#credentials), plus `.claude.json`, shell and database history,
  keychains and browser profiles.
- The code gets only `PATH`, `HOME`, `TMPDIR`, `USER`, `LANG`, `LC_*`, `TZ` and
  `CTX_FILE` from the environment.

When the sandbox blocks something, the output ends with a `[sandbox]` notice.
Code whose first line is `# no-sandbox` is left to the prompt.

Text matching only decides whether to prompt. Foreground `shell` and `python` are
sandboxed, with or without `file`. These still prompt:

- Shell with a command outside the hook's list of readers (`gh`, `go`, `mkdir`,
  `cp`, `npm`, `xargs` and `python3` are not on it), a `git` subcommand that
  writes or uses the network, `sed -i`, `find -exec` or `-delete`, `sort -o`,
  `git grep -O`, `--ext-diff`, `--textconv`, `rg --pre`, awk's `system(`,
  `getline` or output pipe, setting `PATH`, `GIT_*` or a pager (also through
  `HOME`, `XDG_CONFIG_HOME`, `for`, `read`, `printf -v` or `${NAME:=…}`), a function
  definition, a background `&`, a redirect to a file, a heredoc, a backtick or
  process substitution.
- Python that mentions writing files, the network, subprocesses, `ctypes`,
  `cffi`, `psutil`, `importlib`, `runpy`, `sys.path`, `__import__`, `eval` or `exec`.
- Shell that runs `git` and names a credential file, or a `rev:path` holding a
  variable, because `git show HEAD:.env` reads git objects, which path rules
  cannot see. Other reads of a credential file run and are refused by the
  sandbox.
- Other languages, background runs and unknown fields.

**Limits of the sandbox:**

- **Other processes' environments are not protected.** macOS does not check the
  call that reads them against a sandbox profile. Code written to get past the
  matching above can print the arguments and environment of your other processes,
  Claude Code's included, with any tokens in them, into the conversation. Do not
  enable this if you might run it on content that tries to make the model do so.
- Any non-credential file you can read may be printed into the conversation,
  including by a recursive search.
- Only programs under system folders, Homebrew, Nix, the Python running the
  hook, and `~/.local/bin`, `~/.cargo/bin`, mise, asdf and pyenv installs can
  run, and only libraries there load. A program or library in the work tree cannot, and one installed elsewhere
  raises the notice. The sandbox does not stop `sh` from reading and running a
  script, but the hook prompts for that command.
- The text match is not a shell parser and misses some commands, for example
  one hidden in a variable that `$((x))` evaluates. The sandbox rules above
  still apply to it.
- A bare repository inside the work tree is ignored (`safe.bareRepository`).
- `.env.example`, `.env.sample` and `.env.template` are readable.
- git cannot open a tracked file that a credential rule protects, such as a
  `*.pem` fixture, so `git status` and `git diff` can report it as modified when
  only its timestamp changed, with no notice.
- An existing hard link to a credential file bypasses the path rules.
- The notice depends on the blocked program reporting the failure. `2>/dev/null`
  hides it, and a program that says nothing, such as `curl -s`, shows no notice.
  macOS awk gives no reason, so any file it cannot open raises the notice.
- context-mode checks your `Bash(...)` deny and ask rules against the rewritten
  code, which shows it only the runner command.
- A secret committed to git can be printed by `git show`, `log -p` or
  `cat-file` without naming its file.
- Resource use is not limited.
- Apple has deprecated `sandbox-exec`.

### Linux: approve listed commands

Without a sandbox, `ctx_execute` is approved only for foreground `shell` code,
with no `file` field, made of the commands below. The same applies on macOS if
`sandbox-exec` is missing.

#### Approved example

```sh
git log --oneline -5 | head -c 400
```

| Command | What qualifies |
| --- | --- |
| `cat`, `head`, `tail`, `ls`, `wc`, `grep`, `sort`, `uniq`, `cut` | A fixed list of flags, all before the first operand. No `grep -r` or `-f`, `tail -f`, `sort -o` or `-T`; `uniq` takes one file (a second is its output). |
| `sed` | Only `sed -n 'N,Mp'` or `sed -n 'Np'`. |
| `jq` | A fixed list of flags and a small filter grammar: paths, `.[]`, `\|`, `,`, `select`, `map`, `keys`, `length`, comparisons, `and`, `or`, `not` and literals. No `.[]` or `,` inside `select` or `map`, only one `.[]` in any pipe or comma segment that has a comparison or `and`/`or`, and at most four commas across a command. |
| `find` | Name, type, size, depth and time tests. No `-exec`, `-delete`, `-ok` or `-fprint*`. |
| `git` | `log`, `diff`, `show`, `status`, `grep`, `ls-files`, `blame`, `rev-parse` with listed flags. No global `-c` or `-C`, no `--output`, `--ext-diff`, `--textconv`, `--no-index`, `grep -O` or `%G` formats, no pathspec globs, escapes or magic, `diff` operands only inside the repository, and no `git` in a request that also uses `cd`. |
| `cd`, `echo` | `cd` with one path; `echo` without options or backslashes. |

Commands are named bare or under `/bin` or `/usr/bin`, at most eight per request,
joined by `;`, newlines, `|`, `&&` or `||`. Redirects, substitutions, unquoted
globs, braces, parentheses, variables, comments, blank lines, a word starting
`~` or `=`, `$` or backslash in double quotes, stacked, grouped, large or very many
repetitions and backreferences in a `grep`, `git` or `find` pattern, numbers over six digits to
`head`, `tail`, `grep` or `cut`, background runs and other languages prompt. So does anything
not listed: a flag missing from the list costs a prompt, while one missing from a
denylist would permit a write.

#### Credentials

**Credential operands are refused**, after symlinks are resolved and including the
path in `rev:path`: `.env*`, anything under `.ssh`, `.aws`, `.gnupg`, `.kube` or
`.docker`, `.netrc`, `.npmrc`, `.pypirc`, `.pgpass`, `.usqlpass`, `.my.cnf`,
`.vault-token`, `.git-credentials` and `credentials` files, SSH private keys by
name, `*.env`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `gh/hosts.yml`, the `usql`
and `gcloud` config folders, `/proc`, `/.vol`, `/.nofollow` and `/.resolve`. Devices and FIFOs are refused too. `Read(...)` deny rules do not inspect
paths inside `ctx_execute` code, so this list is the hook's own.

**Security boundary on Linux:** this is not a sandbox or confidentiality filter. It checks
only the operands you can see in the command. A search or diff can still print a
secret that sits in a tracked or unlisted file, and any other file you can read,
inside or outside the workspace, qualifies. Output size is not limited, and
memory grows with the size of the files a command is given. `git status` and `git diff` may refresh `.git/index`.
`PATH`, local and global git config (which can name programs that `git diff`,
`log`, `show` and `status` run), the shell and its startup files, the inherited
environment, Python and the context-mode runtime are trusted. A relative path is
checked against the session directory and the project root; a symlink in any
other directory is not seen. Do not enable this where those assumptions do not
hold.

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
