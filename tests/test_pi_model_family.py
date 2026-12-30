"""Behaviour of pi/extensions/model-family.ts: a selector picks the newest model in a family."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

MODEL_FAMILY_TS = Path(__file__).parent.parent / "pi" / "extensions" / "model-family.ts"
_CLEAN_ENV = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}

_NODE = shutil.which("node")
_NODE_TOO_OLD = _NODE is None or int(
    subprocess.run([_NODE, "--version"], capture_output=True, text=True).stdout.lstrip("v").split(".")[0]
) < 22
requires_node = pytest.mark.skipif(_NODE_TOO_OLD, reason="requires Node >= 22 (--experimental-strip-types)")

_DRIVER = """
import { pathToFileURL } from "node:url";
const [, , modPath, casesJson] = process.argv;
const { pickModel } = await import(pathToFileURL(modPath).href);
console.log(JSON.stringify(JSON.parse(casesJson).map(([selectors, ids]) => pickModel(selectors, ids) ?? null)));
"""

_CASES = {
    "newest_wins": (["claude-opus-{v}"], ["claude-opus-4-8", "claude-opus-5-5", "claude-opus-5"], "claude-opus-5-5"),
    "bare_major_is_older_than_its_minor": (["claude-sonnet-{v}"], ["claude-sonnet-5", "claude-sonnet-5-5"], "claude-sonnet-5-5"),
    "minor_compares_numerically": (["glm-{v}"], ["glm-5.9", "glm-5.10", "glm-5.3"], "glm-5.10"),
    "major_compares_numerically": (["glm-{v}"], ["glm-9", "glm-10"], "glm-10"),
    "dated_id_is_not_a_version": (
        ["claude-opus-{v}"], ["claude-opus-5-5", "claude-opus-6-20270101", "claude-opus-4-20250514"], "claude-opus-5-5",
    ),
    "suffixed_siblings_are_excluded": (
        ["gemini-{v}-flash"],
        ["gemini-3.8-flash", "gemini-4-flash-lite", "gemini-4-flash-preview", "gemini-4-flash-latest"],
        "gemini-3.8-flash",
    ),
    "prefixed_lookalike_is_excluded": (["glm-{v}"], ["glm-5.3", "x-glm-9", "glm-9-flash"], "glm-5.3"),
    "literal_dot_is_not_a_wildcard": (["grok-4.5-{v}"], ["grok-4x5-9", "grok-4.5-1"], "grok-4.5-1"),
    "first_matching_selector_wins": (
        ["gemini-4-argon", "gemini-{v}-pro-preview"], ["gemini-9-pro-preview", "gemini-4-argon"], "gemini-4-argon",
    ),
    "later_selector_covers_a_missing_first": (
        ["gemini-4-argon", "gemini-{v}-pro-preview"],
        ["gemini-2.5-pro-preview", "gemini-3.1-pro-preview"],
        "gemini-3.1-pro-preview",
    ),
    "exact_selector_ignores_siblings": (["gemini-4-argon"], ["gemini-4-argon-2", "gemini-4-argon"], "gemini-4-argon"),
    "newer_release_beats_an_older_preview": (
        ["gemini-{v}-pro{preview?}"], ["gemini-3.1-pro-preview", "gemini-3.5-pro"], "gemini-3.5-pro",
    ),
    "newer_preview_beats_an_older_release": (
        ["gemini-{v}-pro{preview?}"], ["gemini-2.5-pro", "gemini-3.1-pro-preview"], "gemini-3.1-pro-preview",
    ),
    "release_beats_preview_of_the_same_version": (
        ["gemini-{v}-pro{preview?}"], ["gemini-3.5-pro-preview", "gemini-3.5-pro"], "gemini-3.5-pro",
    ),
    "optional_preview_admits_no_other_suffix": (
        ["gemini-{v}-pro{preview?}"], ["gemini-4-pro-preview-customtools", "gemini-3.1-pro-preview"], "gemini-3.1-pro-preview",
    ),
    "no_match": (["claude-opus-{v}"], ["claude-sonnet-5-5"], None),
    "empty_pool": (["claude-opus-{v}"], [], None),
}


@pytest.fixture(scope="module")
def picked(tmp_path_factory):
    assert _NODE is not None
    driver = tmp_path_factory.mktemp("model-family") / "driver.mjs"
    driver.write_text(_DRIVER, encoding="utf-8")
    payload = json.dumps([[selectors, ids] for selectors, ids, _ in _CASES.values()])
    result = subprocess.run(
        [_NODE, "--experimental-strip-types", str(driver), str(MODEL_FAMILY_TS), payload],
        capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
    )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    return dict(zip(_CASES, json.loads(result.stdout)))


@requires_node
@pytest.mark.parametrize("case", _CASES)
def test_pick_model(picked, case):
    assert picked[case] == _CASES[case][2]


@requires_node
def test_model_family_is_sdk_free():
    text = MODEL_FAMILY_TS.read_text(encoding="utf-8")
    assert "pi-coding-agent" not in text
    assert "import " not in text
