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


# ---------------------------------------------------------------------------
# Durable store: storage key, single-writer lock, orphan sweep.
# ---------------------------------------------------------------------------

_STORE_DRIVER = """
import { existsSync, mkdirSync, readFileSync, statSync, utimesSync, writeFileSync } from "node:fs";
import { hostname } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const config = JSON.parse(process.argv[2]);
const store = await import(pathToFileURL(`${config.extensions}/durable-store.ts`).href);
const out = {};
const rootDir = store.durableRoot({ PI_CODING_AGENT_DIR: config.agentDir });
out.root = rootDir;

out.keys = {
  plain: store.sessionStorageKey("0199-abc.DEF_1"),
  hostile: store.sessionStorageKey("../../etc/passwd"),
  dots: store.sessionStorageKey(".."),
};
try { store.sessionStorageKey(""); out.emptyKey = "accepted"; } catch { out.emptyKey = "refused"; }

const sessionFile = join(config.agentDir, "session.jsonl");
writeFileSync(sessionFile, "{}");
const open = (key, extra = {}) =>
  store.openStore(rootDir, key, { sessionFile, piDurableVersion: "1.7.0", ...extra });

const first = open("live");
out.dirMode = statSync(first.directory).mode & 0o777;
out.metaMode = statSync(join(first.directory, "meta.json")).mode & 0o777;
out.meta = JSON.parse(readFileSync(join(first.directory, "meta.json"), "utf8"));
try { open("live"); out.secondOpen = "opened"; } catch (error) { out.secondOpen = error.message; }
first.release();
open("live").release();
out.reopenedAfterRelease = true;

const lockOf = (key) => join(rootDir, key, "lock");
const writeLock = (key, body) => { mkdirSync(join(rootDir, key), { recursive: true }); writeFileSync(lockOf(key), body); };
// A pid above any platform's pid ceiling, so no live process can hold it.
const deadHolder = JSON.stringify({ pid: 2147483600, hostname: hostname(), nonce: "x" });
writeLock("dead", deadHolder);
open("dead").release();
out.deadReclaimed = true;
writeLock("foreign", JSON.stringify({ pid: 2147483600, hostname: "some-other-host", nonce: "x" }));
try { open("foreign"); out.foreign = "opened"; } catch { out.foreign = "refused"; }
writeLock("reclaiming", deadHolder);
mkdirSync(`${lockOf("reclaiming")}.reclaim`);
try { open("reclaiming"); out.contended = "opened"; } catch { out.contended = "refused"; }

// Releasing must not remove a lock someone else now holds.
const mine = open("owned");
writeFileSync(lockOf("owned"), JSON.stringify({ pid: process.pid, hostname: hostname(), nonce: "other" }));
mine.release();
out.foreignLockSurvivesRelease = existsSync(lockOf("owned"));

const make = (key, meta) => {
  const handle = open(key, meta);
  handle.release();
  return handle.directory;
};
const dirs = {
  keep: make("keep"),
  current: make("current", { sessionFile: join(config.agentDir, "not-written-yet.jsonl") }),
  gone: make("gone", { sessionFile: join(config.agentDir, "deleted.jsonl") }),
  oldVersion: make("old-version", { piDurableVersion: "1.6.0" }),
  stale: make("stale"),
};
const staleMeta = JSON.parse(readFileSync(join(dirs.stale, "meta.json"), "utf8"));
writeFileSync(join(dirs.stale, "meta.json"), JSON.stringify({ ...staleMeta, lastOpenedAt: Date.now() - 15 * 86400000 }));
const busy = open("busy", { sessionFile: join(config.agentDir, "deleted.jsonl") });
dirs.busy = busy.directory;
dirs.freshNoMeta = join(rootDir, "fresh-no-meta");
mkdirSync(dirs.freshNoMeta);
dirs.oldNoMeta = join(rootDir, "old-no-meta");
mkdirSync(dirs.oldNoMeta);
const past = new Date(Date.now() - 2 * 86400000);
utimesSync(dirs.oldNoMeta, past, past);

store.sweepOrphans(rootDir, { piDurableVersion: "1.7.0", currentKey: "current" });
out.survivors = Object.fromEntries(Object.entries(dirs).map(([name, dir]) => [name, existsSync(dir)]));
busy.release();
store.sweepOrphans(join(config.agentDir, "does-not-exist"), { piDurableVersion: "1.7.0" });
out.sweptMissingRoot = true;
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def store_result(tmp_path_factory):
    if _NODE_MAJOR is None or _NODE_MAJOR < 22:
        pytest.skip("requires Node >= 22")
    base = tmp_path_factory.mktemp("durable-store")
    agent_dir = base / "agent"
    agent_dir.mkdir()
    result = _run_driver(
        base, _STORE_DRIVER, {"extensions": str(EXTENSIONS_DIR), "agentDir": str(agent_dir)}
    )
    result["agentDir"] = str(agent_dir)
    return result


def test_store_lives_under_the_agent_directory(store_result):
    assert store_result["root"] == str(Path(store_result["agentDir"]) / "swe-workbench" / "durable")


def test_storage_key_is_the_session_id_or_its_hash(store_result):
    keys = store_result["keys"]
    assert keys["plain"] == "0199-abc.DEF_1"
    for hostile in (keys["hostile"], keys["dots"]):
        assert "/" not in hostile and hostile.strip(".")
        assert len(hostile) == 64
    assert store_result["emptyKey"] == "refused"


def test_store_is_private_and_records_its_session(store_result):
    assert store_result["dirMode"] == 0o700
    assert store_result["metaMode"] == 0o600
    meta = store_result["meta"]
    assert meta["version"] == 1 and meta["piDurableVersion"] == "1.7.0"
    assert meta["sessionFile"].endswith("session.jsonl")
    assert {"createdAt", "lastOpenedAt"} <= meta.keys()


def test_a_live_lock_refuses_a_second_writer(store_result):
    assert "locked by pid" in store_result["secondOpen"]
    assert store_result["reopenedAfterRelease"]


def test_only_a_provably_dead_local_lock_is_reclaimed(store_result):
    assert store_result["deadReclaimed"]
    assert store_result["foreign"] == "refused"
    assert store_result["contended"] == "refused"
    assert store_result["foreignLockSurvivesRelease"]


def test_sweep_removes_only_orphans(store_result):
    assert store_result["survivors"] == {
        "keep": True,
        "current": True,
        "gone": False,
        "oldVersion": False,
        "stale": False,
        "busy": True,
        "freshNoMeta": True,
        "oldNoMeta": False,
    }
    assert store_result["sweptMissingRoot"]
