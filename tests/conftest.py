import os
import shutil
import subprocess
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

import pytest


def _is_shims_dir(entry: str) -> bool:
    return os.path.basename(entry.rstrip("/")) == "shims"


def path_without_shims(path: str | None = None) -> str:
    """`path` (default: the ambient PATH) with version-manager `shims` dirs removed.

    A test that overrides HOME runs outside the developer's mise/asdf/pyenv
    configuration, where a shim for a tool the manager does not own errors out
    instead of falling through to the system binary. CI has real binaries on
    PATH; dropping shim dirs gives local runs the same resolution.
    """
    source = os.environ.get("PATH", "") if path is None else path
    return os.pathsep.join(e for e in source.split(os.pathsep) if e and not _is_shims_dir(e))


def real_tool_path(name: str, *, required: bool = True) -> str | None:
    """Resolve `name` to a real binary, skipping version-manager shim dirs.

    A test that writes a PATH-prepended wrapper which `exec`s `shutil.which(name)`
    loops forever when that result is a mise/asdf/pyenv shim for a tool the
    manager does not actually own: the shim falls back to the next `name` on PATH,
    which is the wrapper itself. Resolve past shim dirs so wrappers exec a real binary.
    """
    found = shutil.which(name, path=path_without_shims()) or shutil.which(name)
    assert found or not required, f"{name} must be installed"
    return found


# _CLEAN_ENV: subprocess-safe environment for tests that spawn git or bash.
#
# When tests run inside a git hook (e.g. pre-push), GIT_DIR is exported and
# inherited by subprocess children — Git then treats temp test repos as if
# they share the host repo's git context, causing failures.
# We strip every GIT_* var, then re-add GIT_CONFIG_NOSYSTEM=1 to ignore the
# system gitconfig for hermeticity. GIT_CONFIG_COUNT/KEY/VALUE_0 additionally
# suppresses commit.gpgsign so tests don't fail on machines with GPG signing
# enabled in ~/.gitconfig (which GIT_CONFIG_NOSYSTEM does not cover).
#
# GITHUB_STEP_SUMMARY is also stripped: GitHub Actions sets it for every step
# of a job, not just steps that opt in. Without stripping it, tests that spawn
# scripts writing to that path (e.g. check-lockfile-additions.sh) would leak
# fabricated content into the real pytest job's Job Summary when this suite
# runs in CI. Tests that want to exercise that write path opt back in via
# env={**_CLEAN_ENV, "GITHUB_STEP_SUMMARY": str(tmp_file)}.
#
# CLAUDE_CODE_SESSION_ID and PI_SESSION_ID are stripped so inherited markers cannot
# authorize session-scratch cleanup; tests opt in with a fake native marker.
#
# SWE_WORKBENCH_PI_TOOLS is also stripped: it's the pi/extensions/ask-user.ts kill switch. If a
# developer or CI shell happens to export it (plausible while testing the kill switch itself),
# every "registers by default" test in tests/test_pi_extension.py and test_pi_contract.py would
# fail unexpectedly on an unrelated ambient value. Tests that want to exercise the kill switch
# opt in explicitly via env={**_CLEAN_ENV, "SWE_WORKBENCH_PI_TOOLS": "0"}.
#
# GIT_TERMINAL_PROMPT=0 is set because fixtures that fake HOME (e.g. _rimba_absent_env)
# make the real ~/.gitconfig credential helper invisible, so any git operation that
# reaches a remote requiring auth has no way to authenticate. Without this, git falls
# back to an interactive username/password prompt on the controlling tty instead of
# failing fast -- which, when the test runs under the pre-push hook, silently freezes
# the developer's terminal on `git push` instead of surfacing a test failure. Failing
# fast is always the correct behaviour for a test subprocess.
#
# Snapshot: built once from os.environ at pytest collection time. Session-scoped
# fixtures that mutate GIT_* vars after import will not be reflected here.
#
# Usage:
#   subprocess.run([...], env=_CLEAN_ENV, ...)
#   subprocess.run([...], env={**_CLEAN_ENV, "KEY": "val"}, ...)
def _clean_environment(source: Mapping[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in source.items()
        if not key.startswith("GIT_")
        and key != "GITHUB_STEP_SUMMARY"
        and key != "CLAUDE_CODE_SESSION_ID"
        and key != "PI_SESSION_ID"
        and key != "SWE_WORKBENCH_PI_TOOLS"
        and key != "SWE_WORKBENCH_PI_DURABLE"
    }


_CLEAN_ENV: Final[MappingProxyType[str, str]] = MappingProxyType(
    _clean_environment(os.environ)
    | {
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "T",
        "GIT_AUTHOR_EMAIL": "t@t.com",
        "GIT_COMMITTER_NAME": "T",
        "GIT_COMMITTER_EMAIL": "t@t.com",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "commit.gpgsign",
        "GIT_CONFIG_VALUE_0": "false",
    }
)

_GIT_DIR_GUARD_SENTINEL: Final[str] = "__pytest_git_dir_sentinel__"


@pytest.fixture(autouse=True, scope="session")
def _git_dir_leak_guard():
    """Fail loudly if any subprocess.run receives GIT_DIR in its env.
    Injects a sentinel GIT_DIR so the guard fires standalone (not just under the hook).
    See tests/README.md for the _CLEAN_ENV pattern.
    Coverage note: patching subprocess.run also covers subprocess.check_output (which
    delegates to run on CPython — implementation detail, not guaranteed by the stdlib spec).
    subprocess.call / check_call go directly to Popen and are NOT covered — avoid them in tests."""
    _orig_run = subprocess.run

    def _guarded_run(*args, **kwargs):
        if "env" in kwargs and kwargs["env"] is not None:
            effective = kwargs["env"]
        else:
            effective = os.environ
        if "GIT_DIR" in effective:
            raise AssertionError(
                "subprocess.run was called with GIT_DIR in its environment. "
                "This leaks the bare repo's git context into git children. "
                "Use env=dict(_CLEAN_ENV) or env={**_CLEAN_ENV, ...}. "
                "See tests/README.md."
            )
        return _orig_run(*args, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("GIT_DIR", _GIT_DIR_GUARD_SENTINEL)
        mp.setattr(subprocess, "run", _guarded_run)
        yield


# scripts/ and tests/ are on sys.path via pyproject.toml [tool.pytest.ini_options] pythonpath.
import validate  # noqa: E402  (available via pyproject.toml pythonpath)


@pytest.fixture(autouse=True)
def reset_validate(monkeypatch, tmp_path):
    """Clear FAILURES/WARNINGS and redirect ROOT to a temp directory before each test.

    Both setup and teardown clear FAILURES/WARNINGS so the fixture is safe under
    pytest-xdist: each worker process gets its own copy of the validate module
    (xdist is process-based, not thread-based), but within a worker the fixture
    still prevents cross-test contamination regardless of execution order.
    """
    validate.FAILURES.clear()
    validate.WARNINGS.clear()
    monkeypatch.setattr(validate, "ROOT", tmp_path)
    yield tmp_path
    validate.FAILURES.clear()
    validate.WARNINGS.clear()
