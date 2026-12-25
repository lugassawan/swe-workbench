"""Behavioural tests for the opt-in Pi Durable dispatch engine (pi/extensions/durable-*.ts).

Each case drives the real TypeScript modules under `node --experimental-strip-types`; model
traffic, where any, goes to pi-ai's faux provider, so nothing here reaches the network.
"""

import json
import os
import shutil
import signal
import subprocess
import time
import uuid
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
    return json.loads(result.stdout.strip().split("\n")[-1])  # U+2028 is data, not a break


# Child gates: a durable child's tools must be stopped by what stops an exec child's.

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


# Durable store: storage key, single-writer lock, orphan sweep.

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
  store.openStore(rootDir, key, { sessionFile, piDurableVersion: "1.11.0", ...extra });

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
const old = open("upgraded", { piDurableVersion: "1.6.0" });
writeFileSync(join(old.storageDirectory, "left-over"), "1");
old.release();
const same = open("upgraded", { piDurableVersion: "1.6.0" });
out.keptForSameVersion = existsSync(join(same.storageDirectory, "left-over"));
same.release();
const upgraded = open("upgraded");
out.keptAcrossVersions = existsSync(join(upgraded.storageDirectory, "left-over"));
upgraded.release();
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
  // A relative path says nothing from another directory, so only age may remove its store.
  relative: make("relative", { sessionFile: "sessions/relative.jsonl" }),
  relativeStale: make("relative-stale", { sessionFile: "sessions/relative.jsonl" }),
};
for (const dir of [dirs.stale, dirs.relativeStale]) {
  const meta = JSON.parse(readFileSync(join(dir, "meta.json"), "utf8"));
  writeFileSync(join(dir, "meta.json"), JSON.stringify({ ...meta, lastOpenedAt: Date.now() - 15 * 86400000 }));
}
const busy = open("busy", { sessionFile: join(config.agentDir, "deleted.jsonl") });
dirs.busy = busy.directory;
dirs.freshNoMeta = join(rootDir, "fresh-no-meta");
mkdirSync(dirs.freshNoMeta);
dirs.oldNoMeta = join(rootDir, "old-no-meta");
mkdirSync(dirs.oldNoMeta);
const past = new Date(Date.now() - 2 * 86400000);
utimesSync(dirs.oldNoMeta, past, past);

store.sweepOrphans(rootDir, { piDurableVersion: "1.11.0", currentKey: "current" });
out.survivors = Object.fromEntries(Object.entries(dirs).map(([name, dir]) => [name, existsSync(dir)]));
busy.release();
store.sweepOrphans(join(config.agentDir, "does-not-exist"), { piDurableVersion: "1.11.0" });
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
    assert meta["version"] == 1 and meta["piDurableVersion"] == "1.11.0"
    assert meta["sessionFile"].endswith("session.jsonl")
    assert {"createdAt", "lastOpenedAt"} <= meta.keys()


def test_storage_from_another_pi_durable_version_is_discarded(store_result):
    assert store_result["keptForSameVersion"] is True
    assert store_result["keptAcrossVersions"] is False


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
        "relative": True,
        "relativeStale": False,
        "busy": True,
        "freshNoMeta": True,
        "oldNoMeta": False,
    }
    assert store_result["sweptMissingRoot"]


# Tool registry: an exact allowlist, with mutation behind the gate.

_TOOLS_DRIVER = """
import { mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const config = JSON.parse(process.argv[2]);
const load = (name) => import(pathToFileURL(`${config.extensions}/${name}`).href);
const { loadDurableSdk } = await load("durable-sdk.ts");
const { buildDurableTools, selectDurableTools } = await load("durable-tools.ts");
const sdk = await loadDurableSdk();

const gated = [];
const tools = buildDurableTools(sdk, async (name, input) => {
  gated.push({ name, input });
  return config.block;
});
const context = sdk.context.BACKGROUND_CONTEXT;
const api = {
  callId: "call-1",
  conversationId: 1,
  env: new sdk.env.NodeExecutionEnv({ cwd: config.cwd }),
  agent: async () => ({ cwd: config.cwd }),
  models: { getModel: () => undefined },
  output() {},
  retainedOutput: () => ({ text: "", truncated: false }),
  outputWindow: undefined,
  diagnostic() {},
  details: async () => {},
};
const run = async (name, args) => {
  try {
    const result = await tools.find((tool) => tool.name === name).execute(args, api, context);
    return { ok: true, text: (result.output ?? []).map((block) => block.text ?? "").join("") };
  } catch (error) {
    return { ok: false, message: error.message };
  }
};

mkdirSync(join(config.cwd, "sub"), { recursive: true });
writeFileSync(join(config.cwd, "seen.txt"), "alpha\\n");
const out = {
  registry: tools.map((tool) => [tool.name, tool.replay ?? "unsafe"]),
  selected: selectDurableTools(tools, ["read", "ls", "task", "subagent", "memory_record", "nope"]).map((t) => t.name),
  write: await run("write", { path: "out.txt", content: "x" }),
  bash: await run("bash", { command: "echo ran > bash.txt" }),
  edit: await run("edit", { path: "seen.txt", edits: [{ oldText: "alpha", newText: "beta" }] }),
};
out.created = { write: existsSync(join(config.cwd, "out.txt")), bash: existsSync(join(config.cwd, "bash.txt")) };
out.seen = readFileSync(join(config.cwd, "seen.txt"), "utf8");
out.gatedNames = gated.map((call) => call.name);
out.ls = await run("ls", {});
out.ask = await run("ask_user_question", { question: "?" });
out.gatedAfterReads = gated.length;
console.log(JSON.stringify(out));
"""


_LOADER_DRIVER = """
import { pathToFileURL } from "node:url";
const config = JSON.parse(process.argv[2]);
const load = (name) => import(pathToFileURL(`${config.extensions}/${name}`).href);
const { loadDurableSdk, PI_DURABLE_VERSION } = await load("durable-sdk.ts");
const attempt = async (...args) => {
  try { await loadDurableSdk(...args); return "loaded"; } catch (error) { return error.message; }
};
const sdk = await loadDurableSdk();
console.log(JSON.stringify({
  pin: PI_DURABLE_VERSION,
  absent: await attempt(async (specifier) => { throw new Error(`Cannot find package '${specifier}'`); }, () => undefined),
  mismatch: await attempt(undefined, () => "1.8.0"),
  missing: Object.entries(config.exports).flatMap(([part, names]) =>
    names.filter((name) => sdk[part][name] === undefined).map((name) => `${part}.${name}`)),
}));
"""

_ADAPTER_EXPORTS = {
    "durable": [
        "Harness", "MemoryStorage", "UsageDoc", "configure", "createRegistry",
        "defineDoc", "defineExtension", "defineTask",
    ],
    "jsonl": ["openNodeJsonlStorage"],
    "tools": ["createBashTool", "createEditTool", "createReadTool", "createWriteTool"],
    "env": ["NodeExecutionEnv"],
    "ai": ["createModels"],
    "context": ["BACKGROUND_CONTEXT"],
    "host": ["createFindTool", "createGrepTool", "createLsTool"],
}


@requires_node
def test_loader_names_the_package_when_it_is_absent_or_wrong_and_exports_hold(tmp_path):
    out = _run_driver(
        tmp_path, _LOADER_DRIVER, {"extensions": str(EXTENSIONS_DIR), "exports": _ADAPTER_EXPORTS}
    )
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    assert out["pin"] == pkg["devDependencies"]["@earendil-works/pi-durable"]
    for message in (out["absent"], out["mismatch"]):
        assert f"@earendil-works/pi-durable@{out['pin']}" in message
    assert "could not be loaded" in out["absent"]
    assert "npm install --prefix ~/.pi/agent @earendil-works/pi-durable@1.11.0" in out["absent"]
    assert "1.8.0" in out["mismatch"]
    assert out["missing"] == []


def _engine_run(tmp_path, body, *, session_file=True, timeout=90):
    """Runs `body` (JS) against the shared faux-provider fixture; `body` fills `out`."""
    agent_dir = tmp_path / "agent"
    cwd = tmp_path / "work"
    agent_dir.mkdir(exist_ok=True)
    cwd.mkdir(exist_ok=True)
    config = {
        "repo": str(ROOT),
        "fixture": (ROOT / "tests" / "pi_durable_harness.mjs").as_uri(),
        "agentDir": str(agent_dir),
        "cwd": str(cwd),
        # Random per run: stands in for the provider key, and is what the disk grep looks for.
        "credential": f"faux-{uuid.uuid4().hex}",
    }
    if session_file:
        config["sessionFile"] = str(agent_dir / "session.jsonl")
    source = (
        'import { existsSync, readdirSync, writeFileSync } from "node:fs";\n'
        'import { join } from "node:path";\n'
        "const config = JSON.parse(process.argv[2]);\n"
        "const { fixture, diskContents, until } = await import(config.fixture);\n"
        "const out = {};\n"
        f"{body}\n"
        'process.stdout.write(JSON.stringify(out) + "\\n", () => process.exit(0));\n'
    )
    result = _run_driver(tmp_path, source, config, timeout=timeout)
    return result, agent_dir, cwd


@requires_node
def test_dispatch_answers_with_usage_and_persists_no_credential(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const { engine, input, call, seenKeys, requests } = await fixture(config);
const result = await engine.dispatch(input("say:final answer"), call());
out.text = result.text;
out.usage = result.usage.totalTokens;
out.lines = result.stdout.split("\\n").length;
await engine.close();
out.keys = [...seenKeys];
const disk = diskContents(config.agentDir);
out.persistedPrompt = disk.includes("say:final answer");
out.leaked = disk.includes(config.credential);
out.keyUsed = requests.length > 0 && requests.every((request) => request.matches);
""",
    )
    assert out["text"] == "final answer"
    assert out["usage"] > 0 and out["lines"] == 1
    assert out["keyUsed"], "the key on the request must come from Pi's registry"
    assert out["persistedPrompt"], "sanity: the grep really reads the stored conversation"
    assert out["leaked"] is False


@requires_node
def test_each_request_is_authenticated_for_the_model_it_uses(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const { engine, input, call, requests } = await fixture(config);
for (const id of ["faux-1", "faux-2", "faux-1"]) {
  await engine.dispatch(input("say:ok", { model: `faux/${id}` }), call());
}
out.requests = requests;
await engine.close();
""",
    )
    assert [request["model"] for request in out["requests"]] == ["faux-1", "faux-2", "faux-1"]
    assert all(request["matches"] for request in out["requests"]), out["requests"]


@requires_node
def test_the_child_model_sees_the_composed_prompt_and_only_the_selected_tools(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const { engine, input, call, requests } = await fixture(config);
const toolNames = ["read", "bash", "grep", "task", "subagent", "memory_record", "task_status"];
await engine.dispatch(input("say:ok", { systemPrompt: "## Preloaded skill: x\\nBODY", toolNames }), call());
out.request = requests[0];
await engine.close();
""",
    )
    assert "## Preloaded skill: x\nBODY" in out["request"]["system"]
    assert sorted(out["request"]["tools"]) == ["bash", "grep", "read"]


@requires_node
def test_gates_stop_a_durable_childs_tool_calls(tmp_path):
    out, _, cwd = _engine_run(
        tmp_path,
        """
const { engine, input, call } = await fixture(config);
out.recursion = (await engine.dispatch(input("bash:touch nested.txt; pi -p x"), call())).text;
out.unlisted = (await engine.dispatch(input("task:{}"), call())).text;
out.plan = (await engine.dispatch(
  input("write:" + JSON.stringify({ path: "planned.txt", content: "x" })), call(),
)).text;
await engine.close();
""",
    )
    assert out["recursion"].startswith("error:")
    assert not (cwd / "nested.txt").exists()
    assert out["unlisted"].startswith("error:"), "`task` is not a tool a durable child has"
    assert out["plan"].startswith("ok:"), "no plan marker in the prompt, so the plan gate is disarmed"


@requires_node
def test_plan_marker_in_the_child_prompt_arms_the_plan_gate(tmp_path):
    out, _, cwd = _engine_run(
        tmp_path,
        """
const { engine, input, call } = await fixture(config);
const args = JSON.stringify({ path: "planned.txt", content: "x" });
// The marker must be a line of its own in the prompt; the fixture reads the tool from line one.
out.text = (await engine.dispatch(input("write:" + args + "\\n<!-- swb-phase: plan -->"), call())).text;
await engine.close();
""",
    )
    assert "Plan phase is active" in out["text"]
    # The child has no submit_plan tool, so the reason must not send it looking for one.
    assert "submit_plan" not in out["text"] and "final answer" in out["text"]
    assert not (cwd / "planned.txt").exists()


@requires_node
def test_a_relative_session_file_is_recorded_as_absolute(tmp_path):
    out, agent_dir, _ = _engine_run(
        tmp_path,
        """
process.chdir(config.cwd);
config.sessionFile = "relative-session.jsonl";
const { engine, ctx } = await fixture(config);
await engine.list(ctx);
await engine.close();
out.expected = join(process.cwd(), "relative-session.jsonl");
""",
    )
    meta_path = agent_dir / "swe-workbench" / "durable" / "sess-durable-test" / "meta.json"
    assert json.loads(meta_path.read_text())["sessionFile"] == out["expected"]


@requires_node
def test_abort_cancels_every_foreground_sibling_but_not_background_work(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const { engine, ctx, input, call } = await fixture(config);
const started = (name) => existsSync(join(config.cwd, name));
const controller = new AbortController();
const background = await engine.submit(input("bash:touch bg; sleep 30", { signal: controller.signal }), call());
const siblings = ["a", "b"].map((name) =>
  engine.dispatch(input(`bash:touch ${name}; sleep 30`, { signal: controller.signal }), call())
    .then(() => "answered", (error) => error.message));
await until(() => started("a") && started("b") && started("bg"));
controller.abort();
out.siblings = await Promise.all(siblings);
out.backgroundAfterEsc = (await engine.get(ctx, background)).status;
out.late = await engine.submit(input("bash:touch late", { signal: controller.signal }), call())
  .then(() => "submitted", (error) => error.message);
out.tasks = (await engine.list(ctx)).length;
out.cancelled = await engine.cancel(ctx, background);
out.backgroundAfterCancel = (await engine.wait(ctx, background)).status;
out.cancelledAgain = await engine.cancel(ctx, background);
out.unknown = [await engine.get(ctx, 999999), await engine.cancel(ctx, 999999)].map((v) => v ?? null);
await engine.close();
""",
    )
    assert out["siblings"] == ["task: child was aborted"] * 2
    assert out["backgroundAfterEsc"] == "running"
    assert out["late"] == "task: child was aborted before it started" and out["tasks"] == 3
    assert out["cancelled"] is True and out["backgroundAfterCancel"] == "aborted"
    assert out["cancelledAgain"] is False
    assert out["unknown"] == [None, False]


@requires_node
def test_background_submit_returns_before_the_child_settles(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const { engine, ctx, input, call } = await fixture(config, { timeoutMs: 200 });
const id = await engine.submit(input("bash:while [ ! -f go ]; do sleep 0.05; done; echo released"), call());
await new Promise((resolve) => setTimeout(resolve, 600));
out.before = (await engine.get(ctx, id)).status;
writeFileSync(join(config.cwd, "go"), "");
const done = await engine.wait(ctx, id);
out.after = done.status;
out.text = done.text;
out.listed = (await engine.list(ctx)).map((task) => [task.agent, task.background, task.status]);
await engine.close();
""",
    )
    assert out["before"] == "running", "a background task is not bound by the foreground timeout"
    assert out["after"] == "completed" and "released" in out["text"]
    assert out["listed"] == [["reviewer", True, "completed"]]


@requires_node
def test_foreground_dispatch_times_out_and_provider_errors_surface(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const { engine, input, call } = await fixture(config, { timeoutMs: 1500 });
const failed = (promise) => promise.then(() => "answered", (error) => error.message);
out.timeout = await failed(engine.dispatch(input("bash:sleep 30"), call()));
out.failure = await failed(engine.dispatch(input("boom"), call()));
await engine.close();
""",
    )
    assert out["timeout"] == "task: child was aborted (timed out)"
    assert out["failure"].startswith("task: child ")


@requires_node
def test_failure_text_is_capped_wherever_it_surfaces(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const { engine, ctx, input, call } = await fixture(config);
out.thrown = await engine.dispatch(input("boom:huge"), call()).then(() => "", (error) => error.message);
const id = await engine.submit(input("boom:huge"), call());
out.stored = (await engine.wait(ctx, id)).error;
await engine.close();
""",
    )
    for message in (out["thrown"], out["stored"]):
        assert "faux exploded" in message and "truncated" in message
        assert len(message) < 51_000


@requires_node
def test_resumed_foreground_work_keeps_its_time_bound(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const first = await fixture(config);
const lost = first.engine.dispatch(first.input("bash:touch fg; sleep 30"), first.call()).catch(() => {});
const background = await first.engine.submit(first.input("bash:touch bg; sleep 30"), first.call());
await until(() => existsSync(join(config.cwd, "fg")) && existsSync(join(config.cwd, "bg")));
await first.engine.close();
await lost;
// Replay-unsafe bash would end the tasks on its own; a replayed model turn that hangs does not.
const second = await fixture(config, { timeoutMs: 400 }, { hang: true });
let resumed = [];
second.engine.onResumed((_ctx, tasks) => { resumed = tasks; });
await second.engine.resume(second.ctx);
const foreground = resumed.find((task) => !task.background);
out.foreground = (await second.engine.wait(second.ctx, foreground.id)).status;
out.background = (await second.engine.get(second.ctx, background)).status;
await second.engine.close();
""",
    )
    assert out["foreground"] == "aborted"
    assert out["background"] == "running"


@requires_node
def test_leftover_work_is_bounded_and_reported_however_the_session_is_opened(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const first = await fixture(config);
const lost = first.engine.dispatch(first.input("bash:touch fg; sleep 30"), first.call()).catch(() => {});
await until(() => existsSync(join(config.cwd, "fg")));
await first.engine.close();
await lost;
// No resume() here: the startup resume failed or never ran, and a tool call opens the store.
const second = await fixture(config, { timeoutMs: 400 }, { hang: true });
const reports = [];
second.engine.onResumed((_ctx, tasks) => reports.push(tasks.map((task) => task.id)));
const listed = await second.engine.list(second.ctx);
out.reports = reports;
out.ids = listed.map((task) => task.id);
out.status = (await second.engine.wait(second.ctx, listed[0].id)).status;
await second.engine.resume(second.ctx);
out.reportsAfter = reports.length;
await second.engine.close();
""",
    )
    assert out["reports"] == [out["ids"]]
    assert out["status"] == "aborted"
    assert out["reportsAfter"] == 1


@requires_node
def test_leftover_work_never_runs_when_it_cannot_be_reported(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const first = await fixture(config);
const lost = first.engine.dispatch(first.input("bash:touch fg; sleep 30"), first.call()).catch(() => {});
await until(() => existsSync(join(config.cwd, "fg")));
await first.engine.close();
await lost;
const second = await fixture(config);
second.engine.onResumed(() => { throw new Error("cannot post the notice"); });
out.failure = await second.engine.resume(second.ctx).then(() => "", (error) => error.message);
await new Promise((resolve) => setTimeout(resolve, 300));
out.requestsWhileUnreported = second.requests.length;
// The failed open let go of the storage, so a later attempt can report and run the work.
const reports = [];
second.engine.onResumed((_ctx, tasks) => reports.push(...tasks.map((task) => task.id)));
await second.engine.resume(second.ctx);
out.status = (await second.engine.wait(second.ctx, reports[0])).status;
out.reports = reports.length;
await second.engine.close();
""",
    )
    assert "cannot post the notice" in out["failure"]
    assert out["requestsWhileUnreported"] == 0
    assert out["reports"] == 1 and out["status"] == "completed"


@requires_node
def test_tasks_beyond_the_first_page_stay_visible_and_resume(tmp_path):
    out, _, _ = _engine_run(
        tmp_path,
        """
const first = await fixture(config, { pageSize: 2 });
for (let i = 0; i < 4; i += 1) await first.engine.dispatch(first.input("say:done"), first.call());
const late = await first.engine.submit(first.input("bash:touch late; sleep 30"), first.call());
await until(() => existsSync(join(config.cwd, "late")));
out.count = (await first.engine.list(first.ctx)).length;
await first.engine.close();
const second = await fixture(config, { pageSize: 2 }, { hang: true });
const reports = [];
second.engine.onResumed((_ctx, tasks) => reports.push(...tasks.map((task) => task.id)));
await second.engine.resume(second.ctx);
out.late = late;
out.reports = reports;
await second.engine.close();
""",
    )
    assert out["count"] == 5
    assert out["reports"] == [out["late"]]


@requires_node
def test_a_session_without_a_file_keeps_nothing_on_disk(tmp_path):
    out, agent_dir, _ = _engine_run(
        tmp_path,
        """
const { engine, input, call, notices } = await fixture(config);
out.text = (await engine.dispatch(input("say:in memory"), call())).text;
out.notices = notices.map((notice) => notice.message);
await engine.close();
""",
        session_file=False,
    )
    assert out["text"] == "in memory"
    assert any("cannot resume" in message for message in out["notices"])
    assert not (agent_dir / "swe-workbench").exists()


# Process A blocks inside both tools and is SIGKILLed there. Its `read` is replaced through the
# engine's SDK loader so a replay-safe call can be caught in flight.
_CRASH_FIRST = """
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const config = JSON.parse(process.argv[2]);
const { fixture } = await import(config.fixture);
const { loadDurableSdk } = await import(pathToFileURL(join(config.repo, "pi/extensions/durable-sdk.ts")).href);
const loadSdk = async () => {
  const sdk = await loadDurableSdk();
  const createReadTool = () => ({
    ...sdk.tools.createReadTool(),
    async execute() {
      writeFileSync(join(config.cwd, "read-started"), "");
      await new Promise(() => {});
    },
  });
  return { ...sdk, tools: { ...sdk.tools, createReadTool } };
};
const { engine, input, call } = await fixture(config, { loadSdk });
const calls = [
  ["read", { path: "seen.txt" }],
  ["bash", { command: "echo ran >> bash-runs; sleep 15" }],
];
setInterval(() => {}, 1000);
await engine.dispatch(input("both:" + JSON.stringify(calls)), call());
"""

_CRASH_LOCKED = """
const config = JSON.parse(process.argv[2]);
const { fixture } = await import(config.fixture);
const { engine, ctx } = await fixture(config);
let message = "resumed";
try { await engine.resume(ctx); } catch (error) { message = error.message; }
console.log(JSON.stringify({ message }));
process.exit(0);
"""

# Process B is the restarted parent: the real dispatcher resumes on session_start.
_CRASH_SECOND = """
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const config = JSON.parse(process.argv[2]);
const { fixture, until } = await import(config.fixture);
const load = (name) => import(pathToFileURL(join(config.repo, "pi/extensions", name)).href);
const { loadDurableSdk } = await load("durable-sdk.ts");
let reads = 0;
const loadSdk = async () => {
  const sdk = await loadDurableSdk();
  const createReadTool = () => {
    const real = sdk.tools.createReadTool();
    return { ...real, execute: (...args) => { reads += 1; return real.execute(...args); } };
  };
  return { ...sdk, tools: { ...sdk.tools, createReadTool } };
};
const { engine, ctx, notices } = await fixture(config, { loadSdk });
const tools = {};
const handlers = {};
const messages = [];
const pi = {
  registerTool(tool) { tools[tool.name] = tool; },
  registerCommand() {},
  on(event, handler) { (handlers[event] ??= []).push(handler); },
  sendMessage(message) { messages.push(message); },
};
const { registerSubagent } = await load("subagent.ts");
registerSubagent(pi, config.repo, undefined, { engine });
for (const handler of handlers.session_start) handler({}, ctx);
await until(() => messages.length > 1);
const tasks = await engine.list(ctx);
const status = await tools.task_status.execute("s", { action: "get", id: tasks[0].id }, undefined, undefined, ctx);
for (const handler of handlers.session_shutdown) await handler({}, ctx);
console.log(JSON.stringify({
  reads, messages: messages.map((message) => message.content), notices,
  answer: status.content[0].text, tasks: tasks.map((task) => [task.status, task.background]),
}));
process.exit(0);
"""


@requires_node
def test_a_killed_parent_resumes_replaying_safe_tools_and_interrupting_the_rest(tmp_path):
    agent_dir = tmp_path / "agent"
    cwd = tmp_path / "work"
    agent_dir.mkdir()
    cwd.mkdir()
    (cwd / "seen.txt").write_text("readable after restart\n", encoding="utf-8")
    config = {
        "repo": str(ROOT),
        "fixture": (ROOT / "tests" / "pi_durable_harness.mjs").as_uri(),
        "agentDir": str(agent_dir),
        "cwd": str(cwd),
        "sessionFile": str(agent_dir / "session.jsonl"),
        "credential": f"faux-{uuid.uuid4().hex}",
    }
    env = dict(_CLEAN_ENV) | {"PI_CODING_AGENT_DIR": str(agent_dir)}
    first = tmp_path / "first.mjs"
    first.write_text(_CRASH_FIRST, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None
    parent = subprocess.Popen(
        [node, "--experimental-strip-types", str(first), json.dumps(config)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 60
        while not ((cwd / "read-started").exists() and (cwd / "bash-runs").exists()):
            assert parent.poll() is None, parent.stderr.read().decode() if parent.stderr else ""
            assert time.monotonic() < deadline, "both tools never started"
            time.sleep(0.05)
        locked = _run_driver(tmp_path, _CRASH_LOCKED, config, env=env)
        assert f"locked by pid {parent.pid}" in locked["message"]
    finally:
        os.killpg(parent.pid, signal.SIGKILL)
        parent.communicate(timeout=30)

    out = _run_driver(
        tmp_path, _CRASH_SECOND, config, env=env | {"SWE_WORKBENCH_PI_DURABLE": "1"}
    )
    assert out["reads"] == 1, "the replay-safe read reruns in the new process"
    assert (cwd / "bash-runs").read_text(encoding="utf-8") == "ran\n", "bash must not rerun"
    assert out["tasks"] == [["completed", False]]
    assert len(out["messages"]) == 2
    assert "Resumed" in out["messages"][0] and "task_status get" in out["messages"][1]
    results = {result["name"]: result for result in json.loads(out["answer"])}
    assert results["read"]["isError"] is False and "readable after restart" in results["read"]["text"]
    assert results["bash"]["isError"] is True and "interrupted" in results["bash"]["text"].lower()


def _tools(tmp_path, block=None):
    cwd = tmp_path / "work"
    cwd.mkdir()
    config = {"extensions": str(EXTENSIONS_DIR), "cwd": str(cwd)}
    if block is not None:
        config["block"] = block
    return _run_driver(tmp_path, _TOOLS_DRIVER, config)


@requires_node
def test_durable_registry_is_an_exact_allowlist(tmp_path):
    out = _tools(tmp_path)
    assert dict(out["registry"]) == {
        "bash": "unsafe",
        "write": "unsafe",
        "edit": "unsafe",
        "read": "safe",
        "grep": "safe",
        "find": "safe",
        "ls": "safe",
        "ask_user_question": "safe",
    }
    assert len(out["registry"]) == 8
    assert out["selected"] == ["read", "ls"], "unknown and excluded names must be dropped"


@requires_node
def test_blocked_mutations_never_reach_the_underlying_tool(tmp_path):
    out = _tools(tmp_path, block="nope: blocked by test")
    for name in ("write", "bash", "edit"):
        assert out[name] == {"ok": False, "message": "nope: blocked by test"}
    assert out["created"] == {"write": False, "bash": False}
    assert out["seen"] == "alpha\n"
    assert out["gatedNames"] == ["write", "bash", "edit"]


@requires_node
def test_allowed_mutations_run_and_reads_skip_the_gate(tmp_path):
    out = _tools(tmp_path)
    for name in ("write", "bash", "edit"):
        assert out[name]["ok"], f"{name}: {out[name]}"
    assert out["created"] == {"write": True, "bash": True}
    assert out["seen"] == "beta\n"
    assert out["ls"]["ok"] and "seen.txt" in out["ls"]["text"] and "sub/" in out["ls"]["text"]
    assert not out["ask"]["ok"] and "requires an interactive UI" in out["ask"]["message"]
    assert out["gatedAfterReads"] == 3
