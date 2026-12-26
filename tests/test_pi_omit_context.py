"""An agent with `omitClaudeMd: true` starts in Pi without AGENTS.md or CLAUDE.md."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import _CLEAN_ENV

ROOT = Path(__file__).parent.parent
SCRIPT = """
import { readFileSync } from "node:fs";
import { parseAgentSpec } from "./pi/extensions/agent-spec.ts";
import { runSubagentAttempt } from "./pi/extensions/subagent-attempt.ts";
const out = {};
for (const name of ["peer-reviewer", "reviewer"]) {
  const spec = parseAgentSpec(readFileSync(`agents/${name}.md`, "utf8"));
  const pi = { exec: async (_cmd, args) => { out[name] = args; return { code: 1, stdout: "", stderr: "stop" }; } };
  await runSubagentAttempt(pi, { prompt: "p", systemPrompt: "s", toolNames: ["read"], cwd: ".",
    omitContextFiles: spec.omitClaudeMd }).catch(() => {});
}
const { startedWithoutContextFiles } = await import("./pi/extensions/guards.ts");
out.skips = [startedWithoutContextFiles(out["peer-reviewer"]), startedWithoutContextFiles(out.reviewer)];
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None or not (ROOT / "node_modules").is_dir(), reason="needs node deps")
def test_only_the_peer_starts_without_context_files():
    result = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", SCRIPT],
                            cwd=ROOT, env=_CLEAN_ENV, capture_output=True, text=True, check=True)
    args = json.loads(result.stdout.strip().splitlines()[-1])
    assert "--no-context-files" in args["peer-reviewer"]
    assert "--no-context-files" not in args["reviewer"]
    assert args["skips"] == [True, False]
    guards = (ROOT / "pi" / "extensions" / "guards.ts").read_text(encoding="utf-8")
    assert guards.count("|| startedWithoutContextFiles(process.argv)) return;") == 2
