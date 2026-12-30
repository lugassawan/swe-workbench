"""The batched jdtls session: warm-up, batch references and the guards around them.

A fake `jdtls` on PATH stands in for the real server, so no JVM is needed.
"""

from __future__ import annotations

import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
LSP = ROOT / "bin" / "swe-workbench-lsp"
_CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


# Speaks just enough LSP: ServiceReady, the source-path list and references are
# all read from FAKE_JDTLS (a JSON file), and every start is logged.
FAKE_JDTLS = r'''#!%s
import json, os, sys
conf = json.load(open(os.environ["FAKE_JDTLS"]))
open(conf["log"], "a").write(json.dumps(sys.argv[1:]) + "\n")

def send(message):
    body = json.dumps(dict(message, jsonrpc="2.0")).encode()
    sys.stdout.buffer.write(b"Content-Length: %%d\r\n\r\n" %% len(body) + body)
    sys.stdout.buffer.flush()

while True:
    length = 0
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            sys.exit(0)
        if line == b"\r\n":
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    msg = json.loads(sys.stdin.buffer.read(length))
    method, params = msg.get("method"), msg.get("params") or {}
    open(conf["log"] + ".methods", "a").write("%%s %%s\n" %% (method, json.dumps(params.get("position"))
                                                             if isinstance(params, dict) else ""))
    if method == "initialized":
        send({"method": "language/status", "params": {"type": conf.get("status", "ServiceReady")}})
    elif method == "exit":
        sys.exit(0)
    elif "id" not in msg:
        continue
    elif method == "textDocument/references" and "%%s:%%d" %% (
            params["textDocument"]["uri"].rsplit("/", 1)[-1], params["position"]["line"] + 1) in conf.get("hang", []):
        continue
    elif method == "workspace/executeCommand":
        send({"id": msg["id"], "result": {"data": [{"path": p} for p in conf["sources"]]}})
    elif method == "textDocument/references":
        uri, line0 = params["textDocument"]["uri"], params["position"]["line"]
        hits = conf["refs"].get("%%s:%%d" %% (uri.rsplit("/", 1)[-1], line0 + 1), [])
        if params["context"]["includeDeclaration"]:
            hits = hits + [uri]
        send({"id": msg["id"], "result": [
            {"uri": u, "range": {"start": {"line": 0, "character": 0}}} for u in hits]})
    else:
        send({"id": msg["id"], "result": None})
''' % sys.executable


@pytest.fixture
def jvm(tmp_path):
    repo = tmp_path / "repo"
    source = repo / "src/main/java/x"
    source.mkdir(parents=True)
    (repo / "build.gradle").write_text("plugins { id 'java' }\n")
    (source / "A.java").write_text("class A {\n    void unused() {}\n}\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "jdtls"
    fake.write_text(FAKE_JDTLS)
    fake.chmod(0o755)
    conf = {"log": str(tmp_path / "starts.log"), "sources": [str(repo / "src/main/java")], "refs": {}}
    env = {
        "PATH": f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin",
        "HOME": str(tmp_path),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "FAKE_JDTLS": str(tmp_path / "conf.json"),
    }

    log = Path(conf["log"])

    def run(*args, stdin="", **overrides):
        Path(env["FAKE_JDTLS"]).write_text(json.dumps({**conf, **overrides}))
        return subprocess.run(
            [sys.executable, str(LSP), *args, "--root", str(repo)],
            input=stdin, capture_output=True, text=True, env=env, timeout=60,
        )

    key = hashlib.sha256(str(repo.resolve()).encode()).hexdigest()[:20]
    return SimpleNamespace(
        run=run, repo=repo, env=env, bindir=bindir,
        starts=lambda: log.read_text().splitlines() if log.exists() else [],
        data=tmp_path / "cache/swe-workbench/jdtls" / key,
        methods=lambda: Path(conf["log"] + ".methods").read_text(),
    )


ANCHOR = json.dumps([{"path": "src/main/java/x/A.java", "line": 2, "symbol": "unused"}])


def _results(proc):
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)["results"]


def test_batch_uses_one_server_and_a_data_dir_keyed_on_the_full_path(jvm):
    anchors = json.dumps(json.loads(ANCHOR) * 3)
    assert len(_results(jvm.run("jvm-refs", stdin=anchors))) == 3
    assert len(jvm.starts()) == 1
    # A system property: jdtls ignores the same name sent as an LSP setting.
    assert json.loads(jvm.starts()[0]) == [
        "--jvm-arg=-Djava.import.generatesMetadataFilesAtProjectRoot=false", "-data", str(jvm.data)]


def test_callers_in_other_files_are_reported_and_the_own_file_is_ignored(jvm):
    own = (jvm.repo / "src/main/java/x/A.java").resolve().as_uri()
    other = (jvm.repo / "src/main/java/x/B.java").resolve().as_uri()
    [result] = _results(jvm.run("jvm-refs", stdin=ANCHOR, refs={"A.java:2": [own, other]}))
    assert result == {"verified": True, "callers": ["src/main/java/x/B.java"]}


def test_a_file_outside_every_source_folder_is_not_called_verified(jvm):
    [result] = _results(jvm.run("jvm-refs", stdin=ANCHOR, sources=[]))
    assert result == {"verified": False, "callers": []}


def test_a_held_lock_means_no_second_server(jvm):
    jvm.data.parent.mkdir(parents=True)
    with open(f"{jvm.data}.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert jvm.run("jvm-refs", stdin=ANCHOR).returncode == 6
        warm = jvm.run("warmup")
    assert warm.returncode == 0 and "busy" in warm.stdout and not jvm.starts()


def test_warmup_fills_the_cache_once_until_a_build_file_changes(jvm):
    assert jvm.run("warmup").returncode == 0 and len(jvm.starts()) == 1
    assert "fresh" in jvm.run("warmup").stdout and len(jvm.starts()) == 1
    (jvm.repo / "build.gradle").write_text("plugins { id 'application' }\n")
    jvm.run("warmup")
    assert len(jvm.starts()) == 2


def test_warmup_does_nothing_outside_a_jvm_build(jvm):
    (jvm.repo / "build.gradle").unlink()
    assert jvm.run("warmup").returncode == 0 and not jvm.starts()


def test_warmup_prunes_caches_of_worktrees_that_are_gone(jvm):
    stale = jvm.data.parent / ("0" * 20)
    stale.mkdir(parents=True)
    (stale / "swb-root").write_text(str(jvm.repo.parent / "deleted-worktree"))
    unknown = jvm.data.parent / "not-ours"
    unknown.mkdir()
    jvm.run("warmup")
    assert not stale.exists() and unknown.exists()


def test_an_import_error_is_not_ready(jvm):
    assert jvm.run("jvm-refs", "--ready-timeout", "2", stdin=ANCHOR, status="Error").returncode == 4


def test_missing_jdtls_exits_3(jvm):
    (jvm.bindir / "jdtls").unlink()
    assert jvm.run("jvm-refs", stdin=ANCHOR).returncode == 3
    warm = jvm.run("warmup")
    assert warm.returncode == 0 and "not installed" in warm.stdout


def test_the_own_file_is_recognised_however_its_uri_is_encoded(jvm):
    own = (jvm.repo / "src/main/java/x/A.java").resolve().as_uri().replace("A.java", "%41.java")
    [result] = _results(jvm.run("jvm-refs", stdin=ANCHOR, refs={"A.java:2": [own]}))
    assert result["callers"] == []


def test_one_slow_answer_does_not_discard_the_batch(jvm):
    anchors = json.dumps([{"path": "src/main/java/x/A.java", "line": n, "symbol": s}
                          for n, s in ((2, "unused"), (1, "A"))])
    slow, fine = _results(jvm.run("jvm-refs", "--timeout", "1", stdin=anchors, hang=["A.java:2"]))
    assert not slow["verified"] and fine["verified"]


def test_anchors_past_the_deadline_are_left_unverified(jvm):
    [result] = _results(jvm.run("jvm-refs", "--deadline", "0", stdin=ANCHOR))
    assert not result["verified"]


def test_the_anchor_is_the_declared_name_not_an_earlier_package_segment(jvm):
    (jvm.repo / "src/main/java/x/A.java").write_text("class A {\n    java.time.Instant time() { return null; }\n}\n")
    jvm.run("jvm-refs", stdin=json.dumps([{"path": "src/main/java/x/A.java", "line": 2, "symbol": "time"}]))
    assert '{"line": 1, "character": 22}' in jvm.methods()


def test_warmup_builds_before_exiting_and_marks_only_a_useful_index(jvm):
    jvm.run("warmup", sources=[])
    jvm.run("warmup")
    assert len(jvm.starts()) == 2 and "java/buildWorkspace" in jvm.methods()


# ── Scanner side: --jvm-verify ───────────────────────────────────────────────

SCANNER = ROOT / "bin" / "swe-workbench-dead-code-scan"

STUB_LSP = r'''#!%s
import json, os, sys
open(os.environ["STUB_LOG"], "a").write(sys.argv[1] + "\n")
if sys.argv[1] != "jvm-refs":
    sys.exit(3)
conf = json.loads(os.environ["STUB_CONF"])
if conf.get("exit"):
    sys.exit(conf["exit"])
anchors = json.load(sys.stdin)
empty = {"verified": False, "callers": []}
json.dump({"results": [conf["by_symbol"].get(a["symbol"], empty) for a in anchors]}, sys.stdout)
''' % sys.executable


@pytest.fixture
def scan(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src/main/java/x").mkdir(parents=True)
    for name in ("Used", "Tested", "Dead", "Unseen"):
        (repo / f"src/main/java/x/{name}.java").write_text(f"class {name} {{}}\n")
    stub = tmp_path / "stub-lsp"
    stub.write_text(STUB_LSP)
    stub.chmod(0o755)
    log = tmp_path / "calls.log"

    def run(*args, **conf):
        stubbed = {"SWB_DEAD_CODE_LSP_BIN": str(stub), "STUB_LOG": str(log), "STUB_CONF": json.dumps(conf)}
        return subprocess.run([sys.executable, str(SCANNER), "--root", str(repo), *args],
                              capture_output=True, text=True, env={**_CLEAN_ENV, **stubbed}, timeout=60)

    return SimpleNamespace(run=run, calls=lambda: log.read_text().split() if log.exists() else [])


def _envelope(proc):
    assert proc.returncode == 0, proc.stderr
    envelope = json.loads(proc.stdout)
    return envelope, {row["symbol"]: row for row in envelope["data"]["candidates"]}


VERDICTS = {
    "Used": {"verified": True, "callers": ["src/main/java/x/Caller.java"]},
    "Tested": {"verified": True, "callers": ["src/test/java/x/TestedTest.java"]},
    "Dead": {"verified": True, "callers": []},
}


def test_the_project_is_never_imported_without_the_flag(scan):
    _envelope(scan.run("--funnel", "auto"))
    assert "jvm-refs" not in scan.calls()


def test_jvm_verify_drops_used_rows_and_names_unverified_ones(scan):
    envelope, rows = _envelope(scan.run("--funnel", "auto", "--jvm-verify", by_symbol=VERDICTS))
    assert scan.calls().count("jvm-refs") == 1
    assert set(rows) == {"Tested", "Dead", "Unseen"} and rows["Tested"]["test_only"]
    assert "jdtls" in envelope["data"]["funnel"].split("+") and envelope["status"] == "ok"
    [warning] = [w for w in envelope["warnings"] if w["code"] == "jdtls-unimported"]
    assert warning["message"].startswith("1 Java candidate")
    assert (rows["Dead"]["jvm_verified"], rows["Unseen"]["jvm_verified"]) == (True, False)


@pytest.mark.parametrize("code, warning", [(3, "jdtls-missing"), (4, "jdtls-skipped"), (6, "jdtls-skipped")])
def test_when_jdtls_cannot_run_the_text_results_stand(scan, code, warning):
    envelope, rows = _envelope(scan.run("--funnel", "auto", "--jvm-verify", exit=code))
    assert len(rows) == 4 and envelope["status"] == "ok"
    assert warning in [w["code"] for w in envelope["warnings"]]
    assert "jdtls" not in envelope["data"]["funnel"].split("+")


def test_the_missing_server_warning_carries_the_install_command(monkeypatch):
    scanner = _load("scan_under_test", SCANNER)
    monkeypatch.setattr(scanner.sys, "platform", "darwin")
    assert "brew install jdtls" in scanner._jdtls_install_hint()
    monkeypatch.setattr(scanner.sys, "platform", "linux")
    monkeypatch.setattr(scanner.shutil, "which", lambda name: None)
    assert "download.eclipse.org/jdtls" in scanner._jdtls_install_hint()


@pytest.mark.parametrize("funnel", ["grep", "native"])
def test_jvm_verify_needs_a_semantic_funnel(scan, funnel):
    assert scan.run("--funnel", funnel, "--jvm-verify").returncode == 1


def test_warmup_finds_a_build_that_is_not_at_the_root(jvm):
    (jvm.repo / "build.gradle").unlink()
    (jvm.repo / "backend").mkdir()
    (jvm.repo / "backend/pom.xml").write_text("<project/>\n")
    jvm.run("warmup")
    assert len(jvm.starts()) == 1
