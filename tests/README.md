# swe-workbench tests

## Running

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r tests/requirements.txt
pytest tests/ -v
```

On a machine shared with other sessions, prefer `scripts/test-all.sh`: it caps workers, runs
`nice`d and queues behind other runs (`pip install pytest-xdist` to parallelise). The pre-push
hook runs no tests; CI runs everything.

After installing the test prerequisites above, run the context-mode permission
hook's focused tests with:

```sh
python3 -m pytest tests/test_context_mode_permission.py tests/test_hooks_json_wiring.py tests/test_validate.py -q
```

## What is covered

| File | Covers |
|---|---|
| `test_validate.py` | Every `check_*` function in `scripts/validate.py` (positive + negative) |
| `test_hooks.py` | All 3 regex blockers in `hooks/hooks.json` (block + allow cases) |
| `test_context_mode_permission.py` | Opt-in context-mode permission policy and hook contract |
| `test_secret_guard.py` | `hooks/secret_guard.py` — 7 units: plumbing/fail-open, HIGH patterns, NEEDS-CONTEXT patterns, `# nosecret` suppression, filename allowlist, Edit routing, hooks.json wiring |
| `test_skill_triggers.py` | BM25 top-1 ranking harness across all 61 skills × their `triggers.txt` fixtures; deliberate-vague acceptance test |
| `test_agent_triggers.py` | BM25 top-1 ranking harness across all 22 agents × their `fixtures/agent_triggers/*.txt` fixtures; distinctiveness ratchet |

Tests are hermetic: `conftest.py` redirects `validate.ROOT` to a `tmp_path` so
no test reads or writes outside of pytest's temporary directory.

## Test fixtures

### `_CLEAN_ENV` (from `conftest.py`)

`swe-workbench` is a bare git repository (`core.bare = true`). When tests run
inside a git hook (e.g. a `pre-push` hook), Git exports `GIT_DIR` pointing at
the bare repo. Any subprocess that calls `git` inherits `GIT_DIR` and Git
mistakenly treats the temp test directory as a bare repo too — causing
hard-to-diagnose test failures.

`_CLEAN_ENV` strips every `GIT_*` environment variable and re-adds
`GIT_CONFIG_NOSYSTEM=1` for system-gitconfig hermeticity, plus
`GIT_TERMINAL_PROMPT=0` so a fixture that fakes `HOME` (and therefore has no
credential helper) fails fast on an unauthenticated remote instead of
blocking on an interactive username/password prompt. Use it whenever a
test spawns a subprocess that runs `git` or a shell script that calls `git`:

```python
# Pass the clean env directly:
subprocess.run(["git", "init", str(tmp_path)], env=_CLEAN_ENV, check=True)

# Extend it with extra vars (PATH stub, CLAUDE_PROJECT_DIR, etc.):
subprocess.run(cmd, env={**_CLEAN_ENV, "MY_VAR": "value"}, check=True)
```

Do **not** pass `env=os.environ` (or omit `env=`) for subprocess sites that
call `git` — the hook-context `GIT_DIR` will leak through and target the
wrong repository.

## Deliberate-break proof (required by issue #76)

To verify that a bug in `validate.py` causes at least one test to fail:

1. Open `scripts/validate.py` and comment out the `fail(...)` call on the line
   that handles a missing `description` field in `check_skills` (around line 127):

   ```python
   # fail(skill_md.relative_to(ROOT), "frontmatter missing required field: 'description'")
   ```

2. Run the targeted test:

   ```bash
   pytest tests/test_validate.py -k "missing_description" -v
   ```

   `TestCheckSkills::test_missing_description_fails` will **fail** because the
   validator no longer records the expected failure.

3. Revert the comment to restore the validator.

To verify `check_template_placeholders` is tested:

1. Open `scripts/validate.py` and comment out the `fail(...)` call inside
   `check_template_placeholders`:

   ```python
   # fail(
   #     template.relative_to(ROOT),
   #     f"undocumented marker '[[detect:{key}]]' — add `{key}` to "
   #     f"'## Project Detection' in {skill_md.relative_to(ROOT)}",
   # )
   ```

2. Run the targeted test:

   ```bash
   pytest tests/test_validate.py -k "orphan_marker" -v
   ```

   `TestCheckTemplatePlaceholders::test_orphan_marker_fails` will **fail** because
   the validator no longer records the expected failure.

3. Revert the comment to restore the validator.

To verify the missing-file path in `check_skill_trigger_fixtures` is tested:

1. Open `scripts/validate.py` and comment out the `fail(...)` call inside
   `check_skill_trigger_fixtures` for the missing-file case:

   ```python
   # fail(
   #     triggers.relative_to(ROOT),
   #     "missing — every skill needs ≥2 trigger fixtures ...",
   # )
   ```

2. Run the targeted test:

   ```bash
   pytest tests/test_validate.py -k "missing_triggers" -v
   ```

   `TestCheckSkillTriggerFixtures::test_missing_triggers_file_fails` will **fail**
   because the validator no longer records the expected failure.

3. Revert the comment to restore the validator.

To verify the `name` vs. filename-stem mismatch path in `check_agents` is tested:

1. Open `scripts/validate.py` and comment out the `fail(...)` call inside `check_agents`
   for the name-mismatch case:

   ```python
   # fail(
   #     agent_md.relative_to(ROOT),
   #     f"frontmatter name {fm['name']!r} does not match filename stem {agent_md.stem!r}",
   # )
   ```

2. Run the targeted test:

   ```bash
   pytest tests/test_validate.py -k "TestCheckAgents and name_mismatch" -v
   ```

   `TestCheckAgents::test_name_mismatch_fails` will **fail** because the validator no
   longer records the expected failure. (`-k "name_mismatch_fails"` alone also matches
   `TestCheckSkills::test_frontmatter_name_mismatch_fails`, which is unaffected by this
   change — the `TestCheckAgents and` prefix selects only the one test this proof is about.)

3. Revert the comment to restore the validator.
