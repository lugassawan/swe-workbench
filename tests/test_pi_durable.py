"""Behavioural tests for the opt-in Pi Durable dispatch engine (pi/extensions/durable-*.ts).

Each case drives the real TypeScript modules under `node --experimental-strip-types`; model
traffic, where any, goes to pi-ai's faux provider, so nothing here reaches the network.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV

ROOT = Path(__file__).parent.parent
EXTENSIONS_DIR = ROOT / "pi" / "extensions"


def _node_major_version():
    node = shutil.which("node")
    if node is None:
        return None
    result = subprocess.run(
        [node, "--version"], capture_output=True, text=True, env=_CLEAN_ENV, timeout=10
    )
    return int(result.stdout.strip().lstrip("v").split(".")[0])


_NODE_MAJOR = _node_major_version()

requires_node = pytest.mark.skipif(
    _NODE_MAJOR is None or _NODE_MAJOR < 22,
    reason="behavioural pi extension tests require Node >= 22 (--experimental-strip-types)",
)


def _run_driver(tmp_path, source, config, *, env=None, timeout=90):
    """Runs a .mjs driver with a JSON config argument and parses its JSON stdout."""
    driver = tmp_path / "driver.mjs"
    driver.write_text(source, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "--experimental-strip-types", str(driver), json.dumps(config)],
        capture_output=True,
        text=True,
        env=dict(_CLEAN_ENV) if env is None else env,
        timeout=timeout,
    )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    return json.loads(result.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------
# Child gates: a durable child's tools must be stopped by what stops an exec child's.
# ---------------------------------------------------------------------------

_GATE_DRIVER = """
import { pathToFileURL } from "node:url";
const config = JSON.parse(process.argv[2]);
const load = (name) => import(pathToFileURL(`${config.extensions}/${name}`).href);
const { createChildGate } = await load("child-gate.ts");

const notices = [];
const ctx = {
  cwd: config.cwd,
  hasUI: true,
  ui: { notify: (message, level) => notices.push({ message, level }) },
  signal: undefined,
  sessionManager: { getSessionId: () => "sess-gate-test" },
};
const runGuard = config.guardThrows ? async () => { throw new Error("spawn boom"); } : undefined;
const gate = createChildGate(config.root, { runGuard });
const results = [];
for (const call of config.calls) {
  results.push((await gate(call.tool, call.input, ctx, { planPhase: call.planPhase === true })) ?? null);
}
console.log(JSON.stringify({ results, notices }));
"""


def _gate(tmp_path, calls, *, root=ROOT, guard_throws=False, env=None):
    return _run_driver(
        tmp_path,
        _GATE_DRIVER,
        {
            "extensions": str(EXTENSIONS_DIR),
            "root": str(root),
            "cwd": str(tmp_path),
            "calls": calls,
            "guardThrows": guard_throws,
        },
        env=env,
    )


@requires_node
def test_child_gate_blocks_nested_pi_dispatch_from_bash(tmp_path):
    out = _gate(tmp_path, [{"tool": "bash", "input": {"command": "pi -p x"}}])
    assert out["results"][0] is not None, "the recursion guard must stop a nested `pi -p`"


@requires_node
def test_child_gate_allows_a_harmless_command(tmp_path):
    out = _gate(tmp_path, [{"tool": "bash", "input": {"command": "echo hi"}}])
    assert out["results"] == [None]


@requires_node
def test_child_gate_fails_closed_for_bash_and_open_for_write_when_guards_cannot_run(tmp_path):
    out = _gate(
        tmp_path,
        [
            {"tool": "bash", "input": {"command": "echo hi"}},
            {"tool": "write", "input": {"path": "a.txt", "content": "x"}},
        ],
        guard_throws=True,
    )
    assert "fail-closed" in out["results"][0]
    assert out["results"][1] is None
    assert any("fail-open" in n["message"] for n in out["notices"])


@requires_node
def test_child_gate_ignores_read_only_tools(tmp_path):
    out = _gate(
        tmp_path,
        [{"tool": "read", "input": {"path": "a.txt"}}, {"tool": "grep", "input": {"pattern": "x"}}],
        guard_throws=True,
    )
    assert out["results"] == [None, None]


@requires_node
def test_child_gate_applies_the_handoff_ownership_denial(tmp_path):
    root = tmp_path / "plugin"
    (root / "bin").mkdir(parents=True)
    envelope = json.dumps(
        {"schema": "swb.handoff/1", "status": "ok", "data": {"decision": "deny", "reason": "leased elsewhere"}}
    )
    # The real runtime is python; a stub with the same envelope isolates the gate wiring.
    (root / "bin" / "swe-workbench-handoff").write_text(
        f"#!/usr/bin/env python3\nimport sys\nprint({envelope!r})\nsys.exit(2)\n", encoding="utf-8"
    )
    out = _gate(tmp_path, [{"tool": "write", "input": {"path": "a.txt", "content": "x"}}], root=root)
    assert out["results"][0] is not None and "leased elsewhere" in out["results"][0]


@requires_node
def test_child_gate_blocks_mutation_outside_plans_dir_only_in_plan_phase(tmp_path):
    call = {"tool": "write", "input": {"path": str(tmp_path / "out.txt"), "content": "x"}}
    out = _gate(tmp_path, [call, {**call, "planPhase": True}])
    assert out["results"][0] is None
    assert out["results"][1] is not None
