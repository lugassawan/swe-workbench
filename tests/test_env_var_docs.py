"""Ratchet: docs/environment-variables.md stays in step with the prefixed keys in code.

Only SWE_WORKBENCH_* / SWB_* names are checked: the repo owns those prefixes, so a
match is a real signal. Unprefixed keys are documented by hand.

tests/ is not scanned — its prefixed names are mostly test stubs, and the test knobs
that matter are set by .github/workflows/, which is.
"""

import re

from validate import ROOT

DOC = ROOT / "docs" / "environment-variables.md"
SCAN_DIRS = (
    "agents",
    "bin",
    "commands",
    "hooks",
    "pi",
    "scripts",
    "skills",
    "shared",
    ".github/workflows",
)
SKIP_PARTS = {"node_modules", "__pycache__"}
TOKEN_RE = re.compile(r"\b(?:SWE_WORKBENCH|SWB)_[A-Z0-9_]+\b")
KEY_IN_CELL_RE = re.compile(r"`([A-Z][A-Z0-9_]*)`")

# Names that match TOKEN_RE but are not settings a person can set.
NOT_ENV = {
    "SWB_FULL_PRELOAD_RETRY": "marker line a child agent prints to stdout",
    "SWB_SESSION_SCRATCH_V1": "version tag in the session-scratch adapter protocol",
    "SWE_WORKBENCH_RUNTIME_DIR": "set inline by a script for its own child process",
}


def _tokens_in_sources():
    """Map each prefixed token to the first source file (sorted order) using it."""
    found = {}
    for tree in SCAN_DIRS:
        for path in sorted((ROOT / tree).rglob("*")):
            rel = path.relative_to(ROOT)
            if not path.is_file() or SKIP_PARTS.intersection(rel.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for token in TOKEN_RE.findall(text):
                found.setdefault(token, rel.as_posix())
    return found


def _documented_keys():
    """Every backticked key in the first column of the doc's tables."""
    assert DOC.is_file(), f"{DOC.relative_to(ROOT)} missing"
    keys = set()
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("|"):
            keys.update(KEY_IN_CELL_RE.findall(line.split("|")[1]))
    return keys


def test_every_prefixed_key_in_code_is_documented():
    documented = _documented_keys()
    missing = {
        key: where
        for key, where in _tokens_in_sources().items()
        if key not in documented and key not in NOT_ENV
    }
    assert not missing, (
        f"add a row to {DOC.relative_to(ROOT)} for each key "
        f"(key: first file using it): {dict(sorted(missing.items()))}"
    )


def test_every_prefixed_name_on_the_page_still_exists_in_code():
    _documented_keys()  # fails cleanly when the page is missing
    named = set(TOKEN_RE.findall(DOC.read_text(encoding="utf-8")))
    stale = sorted(named - _tokens_in_sources().keys())
    assert not stale, f"names on the page that no source uses any more: {stale}"


def test_names_that_are_not_settings_are_explained_on_the_page():
    _documented_keys()  # fails cleanly when the page is missing
    named = set(TOKEN_RE.findall(DOC.read_text(encoding="utf-8")))
    unexplained = sorted(NOT_ENV.keys() - named)
    assert not unexplained, f"NOT_ENV names the page never explains: {unexplained}"


def test_not_env_allowlist_has_no_dead_entries():
    undocumented = _tokens_in_sources().keys() - _documented_keys()
    dead = sorted(NOT_ENV.keys() - undocumented)
    assert (
        not dead
    ), f"NOT_ENV entries that are gone from code or documented as settings: {dead}"


def test_docs_readme_indexes_the_reference():
    text = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    assert (
        f"]({DOC.name})" in text
    ), f"docs/README.md missing index entry for {DOC.name}"
