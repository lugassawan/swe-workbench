"""Java and Kotlin coverage for bin/swe-workbench-dead-code-scan."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_dead_code_scan_script import ROOT, _env, _find, _load_module, _run, _scan, _write

MODULE = _load_module()


def _defs(ext, text):
    return [(d.name, d.kind, d.line) for d in MODULE.parse_text(f"src/A{ext}", ext, text).defs]


def _symbols(envelope, keep_class="candidate"):
    return sorted(r["symbol"] for r in envelope["data"]["candidates"] if r["keep_class"] == keep_class)


# ── Parsing ──────────────────────────────────────────────────────────────────


def test_java_types_and_direct_members_only():
    text = """package x;
import java.util.List;
public class Orders {
    private final List<String> names = build();
    private Runnable r = new Runnable() { public void run() {} };
    static { setup(); }
    Orders(int a) { this.check(a); }
    @Override public String toString() { return find(1); }
    private <T> List<T> find(int id) throws Exception {
        if (id > 0) { helper(id); }
        return null;
    }
    interface Inner { void call(); }
    record Pair(int a, int b) {}
    enum Color { RED("r"), GREEN("g") { int x() { return 1; } };
        private String code() { return ""; }
    }
}
"""
    assert _defs(".java", text) == [
        ("Orders", "class", 3),
        ("toString", "method", 8),
        ("find", "method", 9),
        ("Inner", "class", 13),
        ("call", "method", 13),
        ("Pair", "class", 14),
        ("Color", "class", 15),
        ("code", "method", 16),
    ]


def test_kotlin_types_members_and_top_level_functions():
    text = """package x
data class Dto(val id: Int, val tag: String = "}")
object Registry {
    val cache = run { mapOf<Int, Int>() }
    companion object {
        fun create(): Registry = Registry
    }
}
fun <T> List<T>.second(): T {
    fun local() = 1
    return this[local()]
}
enum class Kind { A, B; fun label() = "x" }
val handler = object : Runnable { override fun run() {} }
fun interface Action { fun act() }
"""
    assert _defs(".kt", text) == [
        ("Dto", "class", 2),
        ("Registry", "class", 3),
        ("create", "method", 6),
        ("second", "function", 9),
        ("Kind", "class", 13),
        ("label", "method", 13),
        ("Action", "class", 15),
        ("act", "method", 15),
    ]


def test_braces_and_names_in_comments_and_strings_do_not_shift_structure():
    java = '''class A {
    // class Ghost {
    /* void ghost() { */
    String s = "{ class Nope {";
    char c = '{';
    String t = """
        } void nope() {
        """;
    void real() {}
}
'''
    kotlin = 'class B {\n    val s = "${m["}"]} {"\n    val r = """\\"""\n    /* a /* nested */ { */\n    fun real() {}\n}\n'
    assert [n for n, _, _ in _defs(".java", java)] == ["A", "real"]
    assert [n for n, _, _ in _defs(".kt", kotlin)] == ["B", "real"]


def test_unbalanced_braces_emit_no_definitions_but_keep_references():
    record = MODULE.parse_text("src/A.java", ".java", "class A {\n    void lost() { use(Other.class);\n}\n")
    assert record.defs == []
    assert record.unparsed
    assert "Other" in record.idents


def test_annotations_same_line_stacked_and_long_blocks():
    long_args = "\n".join(f'        "v{i}",' for i in range(40))
    text = f"""class A {{
    @Bean public Foo foo() {{ return null; }}
    @Deprecated @Scheduled(cron = "x") void tick() {{}}
    @GetMapping(value = {{
{long_args}
    }})
    public String list() {{ return ""; }}
    @Deprecated @SuppressWarnings({{"a"}}) void old() {{}}
}}
"""
    defs = {d.name: d for d in MODULE.parse_text("src/A.java", ".java", text).defs}
    assert [n for n in ("foo", "tick", "list", "old") if defs[n].registered] == ["foo", "tick", "list"]


def test_note_and_marker_sit_above_the_annotations(tmp_path):
    _write(tmp_path, "src/main/java/A.java", """class A {
    // dead-code: keep called by ops scripts
    @Deprecated
    void rerun() {}
}
""")
    _, envelope = _scan(tmp_path)
    row = _find(envelope["data"]["candidates"], "rerun")
    assert (row["keep_class"], row["keep_reason"], row["line"]) == ("justified", "called by ops scripts", 4)


# ── Scanning and paths ───────────────────────────────────────────────────────


def test_unused_java_and_kotlin_symbols_are_candidates(tmp_path):
    _write(tmp_path, "src/main/java/x/Orphan.java", "package x;\nclass Orphan {}\n")
    _write(tmp_path, "src/main/kotlin/x/util.kt", "package x\nfun orphanFn() = 1\n")
    _, envelope = _scan(tmp_path)
    assert _symbols(envelope) == ["Orphan", "orphanFn"]


def test_class_used_only_from_a_port_out_package_is_not_reported(tmp_path):
    _write(tmp_path, "src/main/java/x/Money.java", "package x;\nclass Money {}\n")
    _write(tmp_path, "src/main/java/x/port/out/Gateway.java",
           "package x.port.out;\nimport x.Money;\nclass Gateway { Money total; }\n")
    _write(tmp_path, "src/main/java/x/build/Main.java",
           "package x.build;\nclass Main { x.port.out.Gateway g; public static void main(String[] a) {} }\n")
    _, envelope = _scan(tmp_path)
    rows = envelope["data"]["candidates"]
    assert _find(rows, "Money") is None and _find(rows, "Gateway") is None
    assert envelope["data"]["scanned_files"] == 3


def test_build_output_dirs_stay_excluded(tmp_path):
    _write(tmp_path, "build/gen/A.java", "class Generated {}\n")
    _write(tmp_path, "app/target/B.java", "class Compiled {}\n")
    _write(tmp_path, "out/mod.py", "def built():\n    pass\n")
    _, envelope = _scan(tmp_path)
    assert envelope["data"]["scanned_files"] == 0


def test_source_set_decides_what_is_a_test(tmp_path):
    for name in ("Prod", "Fixture", "Integration"):
        _write(tmp_path, f"src/main/java/x/{name}.java", f"package x;\nclass {name} {{}}\n")
    _write(tmp_path, "src/testFixtures/java/x/F.java", "class F { Fixture f; }\n")
    _write(tmp_path, "src/integrationTest/kotlin/x/I.kt", "val i = Integration()\n")
    _write(tmp_path, "src/main/java/x/spec/S.java", "package x.spec;\nclass S { Prod p; }\n")
    _, envelope = _scan(tmp_path)
    rows = envelope["data"]["candidates"]
    assert _find(rows, "Prod") is None
    assert _find(rows, "Fixture")["test_only"] and _find(rows, "Integration")["test_only"]
    assert _find(rows, "S") is not None


def test_jvm_suffix_fallback_outside_source_sets():
    assert MODULE._is_test_path("app/FooTest.java") and MODULE._is_test_path("app/FooIT.kt")
    assert not MODULE._is_test_path("app/spec/Foo.java")
    assert not MODULE._is_test_path("src/main/java/x/ABTest.java")
    assert MODULE._is_test_path("pkg/spec/foo.py")


def test_jvm_files_leave_python_rows_identical(tmp_path):
    _write(tmp_path, "src/mod.py", "def orphan_fn():\n    return 1\n\n\ndef helper():\n    return 2\n")
    _, before = _scan(tmp_path)
    _write(tmp_path, "src/main/java/A.java", "class A { String s = \"orphan_fn\"; void helper() { helper(); } }\n")
    _write(tmp_path, "app.yaml", "job: orphan_fn\n")
    _, after = _scan(tmp_path)
    python_rows = [r for r in after["data"]["candidates"] if r["path"].endswith(".py")]
    assert python_rows == before["data"]["candidates"]


# ── Classification ───────────────────────────────────────────────────────────


def _rows(tmp_path, files):
    for rel, text in files.items():
        _write(tmp_path, rel, text)
    _, envelope = _scan(tmp_path)
    return {r["symbol"]: r for r in envelope["data"]["candidates"]}


def _keep(rows):
    return {name: row["keep_class"] for name, row in rows.items()}


def test_java_structural_safe_keeps(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/A.java": """class A {
    private String name;
    private boolean active;
    String getName() { return name; }
    void setName(String n) { this.name = n; }
    boolean isActive() { return active; }
    String getComputed() { return "x"; }
    @Override public int hashCode() { return 1; }
    private void readObject(java.io.ObjectInputStream in) {}
    Object readResolve() { return this; }
}
"""})
    assert _keep(rows) == {
        "A": "candidate", "getComputed": "safe-keep", "getName": "safe-keep", "setName": "safe-keep",
        "isActive": "safe-keep", "hashCode": "safe-keep", "readObject": "safe-keep", "readResolve": "safe-keep",
    }


def test_kotlin_override_operator_and_jvm_name_are_kept(tmp_path):
    rows = _rows(tmp_path, {"src/main/kotlin/a.kt": """class V {
    override fun toString() = ""
    operator fun plus(o: V) = o
}
@JvmName("renamed")
fun original() = 1
@Suppress("unused")
fun dead() = 2
"""})
    assert _keep(rows) == {
        "V": "candidate", "toString": "safe-keep", "plus": "safe-keep", "original": "safe-keep", "dead": "candidate",
    }


def test_types_holding_main_or_a_registered_member_are_kept(tmp_path):
    rows = _rows(tmp_path, {
        "src/main/java/App.java": "class App { public static void main(String[] a) {} }\n",
        "src/main/java/Jobs.java": "class Jobs { @Scheduled void tick() {} }\n",
        "src/main/java/Props.java": "class Props { @Value(\"x\") private String url; }\n",
        "src/main/kotlin/Boot.kt": "class Boot { companion object { @JvmStatic fun main(a: Array<String>) {} } }\n",
        "src/main/java/Equal.java": "class Equal { @Override public String toString() { return \"\"; } }\n",
    })
    for name in ("App", "Jobs", "Props", "Boot"):
        assert rows[name]["keep_class"] == "safe-keep", name
    assert rows["Equal"]["keep_class"] == "candidate"


def test_unused_class_with_constructor_and_logger_is_reported(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/Stale.java": """class Stale {
    private static final Logger log = LoggerFactory.getLogger(Stale.class);
    Stale() {}
    static Stale create() { return new Stale(); }
}
"""})
    assert rows["Stale"]["keep_class"] == "candidate"


def test_type_named_elsewhere_in_its_file_is_used(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/A.java": "class A { B b; }\nclass B {}\n"})
    assert "B" not in rows and "A" in rows


def test_overload_declarations_are_not_uses_and_require_is_not_dynamic(tmp_path):
    rows = _rows(tmp_path, {
        "src/main/kotlin/a.kt": "fun load(a: Int) = a\nfun load(a: String) = a\nfun guard() {}\n",
        "src/main/kotlin/b.kt": 'val x = require(true) { "guard" }\n',
    })
    assert rows["load"]["keep_class"] == "candidate"
    assert rows.get("guard") is None  # named in a string: counted as a use


# ── Published libraries ──────────────────────────────────────────────────────

LIB = "package x;\npublic class Api {}\n"


def _api_class(tmp_path, build_files, source=LIB, path="lib/src/main/java/x/Api.java"):
    return _rows(tmp_path, {**build_files, path: source})["Api"]


@pytest.mark.parametrize("build_files", [
    {"lib/build.gradle": "plugins {\n    id 'java-library'\n    id 'maven-publish'\n}\n"},
    {"lib/build.gradle.kts": "plugins {\n    `maven-publish`\n}\n"},
    {"lib/build.gradle.kts": 'plugins {\n    id("com.vanniktech.maven.publish") version "1"\n}\n'},
    {"pom.xml": "<project><distributionManagement/></project>", "lib/pom.xml": "<project/>"},
    {"lib/pom.xml": "<project><artifactId>central-publishing-maven-plugin</artifactId></project>"},
    {"buildSrc/src/main/kotlin/c.gradle.kts": "plugins { `maven-publish` }\n", "lib/build.gradle.kts": ""},
], ids=["groovy", "kotlin-dsl", "vanniktech", "pom-ancestor", "central", "buildSrc"])
def test_public_class_in_a_published_library_is_exported_api(tmp_path, build_files):
    row = _api_class(tmp_path, build_files)
    assert (row["keep_class"], row["keep_reason"]) == ("safe-keep", "exported API")


@pytest.mark.parametrize("build_files", [
    {},
    {"lib/build.gradle": "plugins { id 'java-library' }\n"},
    {"lib/build.gradle": "// id 'maven-publish'\n"},
    {"lib/pom.xml": "<project><!-- <distributionManagement/> --></project>"},
    {"pom.xml": "<project><distributionManagement/></project>",
     "lib/pom.xml": "<project><packaging>war</packaging></project>"},
    {"build.gradle": "subprojects { apply plugin: 'maven-publish' }\n",
     "lib/build.gradle": "plugins {\n    id 'org.springframework.boot'\n}\n"},
    {"build.gradle.kts": "plugins { `maven-publish` }\n", "lib/build.gradle.kts": "plugins {\n    application\n}\n"},
], ids=["no-build", "java-library", "commented", "xml-comment", "war", "spring-boot", "application"])
def test_public_class_in_an_application_is_a_candidate(tmp_path, build_files):
    assert _api_class(tmp_path, build_files)["keep_class"] == "candidate"


@pytest.mark.parametrize("path, source", [
    ("lib/src/main/java/x/Api.java", "class Api {}\n"),
    ("lib/src/main/kotlin/x/Api.kt", "internal class Api\n"),
])
def test_non_public_types_in_a_library_are_still_candidates(tmp_path, path, source):
    row = _api_class(tmp_path, {"lib/build.gradle": "plugins { id 'maven-publish' }\n"}, source, path)
    assert row["keep_class"] == "candidate"


def test_library_detection_holds_in_diff_mode(tmp_path):
    _write(tmp_path, "build.gradle", "plugins { id 'maven-publish' }\n")
    _write(tmp_path, "src/main/java/x/Api.java", LIB)
    diff = "--- /dev/null\n+++ b/src/main/java/x/Api.java\n@@ -0,0 +1,2 @@\n+package x;\n+public class Api {}\n"
    patch = _write(tmp_path, "change.diff", diff)
    _, envelope = _scan(tmp_path, "--diff-from", str(patch))
    assert _find(envelope["data"]["candidates"], "Api")["keep_class"] == "safe-keep"


# ── Hostile input ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("rel, text", [
    ("src/A.kt", 'val s = "' + "${a}" * 40),
    ("src/A.kt", "/*" * 40_000),
    ("src/A.java", 'String s = "' + "${a}" * 40),
    ("lib/build.gradle", "/*\n" * 40_000 + "<!--" * 40_000),
    ("lib/build.gradle", "id" + " " * 40_000 + "\n" * 40_000),
], ids=["kotlin-template", "kotlin-comment", "java-string", "build-comments", "build-whitespace"])
def test_hostile_input_is_scanned_in_linear_time(tmp_path, rel, text):
    _write(tmp_path, "lib/src/main/java/x/Api.java", LIB)
    _write(tmp_path, rel, text)
    proc = _run(["--root", str(tmp_path), "--funnel", "grep"], timeout=10)
    assert proc.returncode == 0, proc.stderr


def test_string_templates_keep_braces_balanced():
    text = 'class A {\n    val s = "${list.map { it }} ${m["}"]} $x {"\n    fun real() {}\n}\n'
    assert [n for n, _, _ in _defs(".kt", text)] == ["A", "real"]


def test_slash_star_in_a_build_string_is_not_a_comment(tmp_path):
    gradle = 'tasks { exclude("**/*.tmp") }\nplugins { id("maven-publish") }\n'
    assert _api_class(tmp_path, {"lib/build.gradle.kts": gradle})["keep_class"] == "safe-keep"


# ── References ───────────────────────────────────────────────────────────────

LIVE_APP = {
    "src/main/java/x/App.java": "package x;\nclass App { public static void main(String[] a) {} }\n",
    "src/main/java/x/Config.java": "package x;\n@Configuration\nclass Config {\n    @Bean Clock clock() { return null; }\n}\n",
    "src/main/java/x/Legacy.java": "package x;\nclass Legacy {}\n",
    "src/main/java/x/PluginImpl.java": "package x;\nclass PluginImpl {}\n",
    "src/main/java/x/OrderMapper.java": "package x;\ninterface OrderMapper {\n    Object findById(long id);\n}\n",
    "src/main/java/x/Auto.java": "package x;\nclass Auto { static class Nested {} }\n",
    "src/main/resources/beans.xml": '<beans><bean class="x.Legacy"/></beans>\n',
    "src/main/resources/mapper/Order.xml": '<mapper namespace="x.OrderMapper"><select id="findById"/></mapper>\n',
    "src/main/resources/META-INF/services/x.spi.Plugin": "x.PluginImpl\n",
    "src/main/resources/META-INF/spring.factories": "k=x.Auto,x.Auto$Nested\n",
}


def test_live_framework_app_has_no_candidates(tmp_path):
    rows = _rows(tmp_path, LIVE_APP)
    assert [n for n, r in rows.items() if r["keep_class"] == "candidate"] == []


@pytest.mark.parametrize("rel, text", [
    ("config/app.yaml", "handler: x.Handler\n"),
    ("app.properties", "handler=x.Handler\n"),
    ("Spec.groovy", "new Handler()\n"),
    ("Main.scala", "val h = new Handler\n"),
    ("build.gradle.kts", 'tasks.run { mainClass = "x.Handler" }\n'),
    ("pom.xml", "<mainClass>x.Handler</mainClass>\n"),
])
def test_reference_only_files_count_as_uses(tmp_path, rel, text):
    rows = _rows(tmp_path, {"src/main/java/x/Handler.java": "class Handler {}\n", rel: text})
    assert "Handler" not in rows


@pytest.mark.parametrize("ext", [".kt", ".groovy"])
def test_property_access_counts_as_a_java_accessor_call(tmp_path, ext):
    rows = _rows(tmp_path, {
        "src/main/java/x/Dto.java": "class Dto {\n    String getTitle() { return \"\"; }\n}\n",
        f"src/main/kotlin/x/use{ext}": "val d = Dto()\nval t = d.title\n",
    })
    assert "getTitle" not in rows


def test_reference_from_test_resources_is_test_only(tmp_path):
    rows = _rows(tmp_path, {
        "src/main/java/x/Stub.java": "class Stub {}\n",
        "src/test/resources/ctx.xml": '<bean class="x.Stub"/>\n',
    })
    assert rows["Stub"]["test_only"] is True


def test_reference_only_files_are_dropped_without_jvm_sources(tmp_path):
    _write(tmp_path, "mod.py", "def f():\n    pass\n")
    _write(tmp_path, "app.yaml", "k: f\n")
    _, envelope = _scan(tmp_path)
    assert envelope["data"]["scanned_files"] == 1


def test_each_file_family_has_its_own_cap(tmp_path):
    for i in range(3):
        _write(tmp_path, f"a{i}.py", "x = 1\n")
        _write(tmp_path, f"b{i}.java", "class B {}\n")
        _write(tmp_path, f"c{i}.xml", "<a/>\n")
    _, envelope = _scan(tmp_path, "--max-files", "4")
    assert (envelope["status"], envelope["data"]["scanned_files"]) == ("ok", 9)
    _, envelope = _scan(tmp_path, "--max-files", "2")
    assert (envelope["status"], envelope["data"]["scanned_files"]) == ("partial", 6)


# ── Diff mode ────────────────────────────────────────────────────────────────


def _new_file_diff(files):
    return "".join(
        f"--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{text.count(chr(10))} @@\n"
        + "".join(f"+{line}\n" for line in text.splitlines())
        for rel, text in files.items()
    )


def _diff_rows(tmp_path, diff):
    patch = _write(tmp_path, "change.diff", diff)
    _, envelope = _scan(tmp_path, "--diff-from", str(patch))
    return {r["symbol"]: r for r in envelope["data"]["candidates"]}


def test_repo_and_diff_modes_agree(tmp_path):
    files = {
        **LIVE_APP,
        "src/main/java/x/Dead.java": "package x;\nclass Dead {\n    void gone() {}\n}\n",
        "src/test/java/x/T.java": "class T { TestedOnly t; }\n",
        "src/main/java/x/TestedOnly.java": "class TestedOnly {}\n",
    }
    repo = _rows(tmp_path, files)
    diff = _diff_rows(tmp_path, _new_file_diff(files))
    view = lambda rows: {n: (r["keep_class"], r["test_only"], r["line"]) for n, r in rows.items()}
    assert view(diff) == view(repo)


def _removal(rel, line):
    return f"--- a/{rel}\n+++ b/{rel}\n@@ -1 +0,0 @@\n-{line}\n"


def test_name_removed_from_xml_orphans_java_but_never_python(tmp_path):
    _write(tmp_path, "src/main/java/x/Legacy.java", "class Legacy {}\n")
    _write(tmp_path, "mod.py", "def helper():\n    pass\n")
    _write(tmp_path, "beans.xml", "")
    rows = _diff_rows(tmp_path, _removal("beans.xml", '<bean class="x.Legacy" init-method="helper"/>'))
    assert (rows["Legacy"]["path"], rows["Legacy"]["diff_relation"]) == ("src/main/java/x/Legacy.java", "orphaned")
    assert len(rows) == 1


def test_name_removed_from_java_does_not_orphan_python(tmp_path):
    _write(tmp_path, "src/main/java/A.java", "")
    _write(tmp_path, "mod.py", "def helper():\n    pass\n")
    assert _diff_rows(tmp_path, _removal("src/main/java/A.java", "helper();")) == {}


def test_jvm_keywords_are_stoplisted_for_jvm_paths_only():
    java = MODULE.derive_scope(_removal("A.java", "public static String load() {"))
    assert java.removed_jvm_idents == {"load"}
    python = MODULE.derive_scope(_removal("a.py", "public = String"))
    assert python.removed_idents == {"public", "String"}


# ── Unanalysed sources and LSP ───────────────────────────────────────────────


def _unanalysed(envelope):
    return [w["message"] for w in envelope["warnings"] if w["code"] == "unanalysed-source"]


def test_unsupported_language_is_named_and_envelope_stays_valid(tmp_path):
    _write(tmp_path, "src/Orders.cs", "class Orders {}\n")
    proc = _run(["--root", str(tmp_path), "--funnel", "grep"])
    envelope = json.loads(proc.stdout)
    [message] = _unanalysed(envelope)
    assert "C#" in message
    assert envelope["status"] == "ok"
    checked = subprocess.run(
        [sys.executable, str(ROOT / "bin" / "swe-workbench-result-check"), "swb.dead-code-scan/1"],
        input=proc.stdout, capture_output=True, text=True, env=_env(),
    )
    assert checked.returncode == 0, checked.stderr


def test_unparsed_jvm_file_is_named(tmp_path):
    _write(tmp_path, "src/main/java/Broken.java", "class Broken {\n")
    _, envelope = _scan(tmp_path)
    [message] = _unanalysed(envelope)
    assert "src/main/java/Broken.java" in message
    assert envelope["status"] == "ok"


def test_diff_mode_warns_only_when_a_changed_file_is_affected(tmp_path):
    _write(tmp_path, "Legacy.cs", "class Legacy {}\n")
    _write(tmp_path, "src/main/java/Broken.java", "class Broken {\n")
    _write(tmp_path, "mod.py", "def f():\n    pass\n")
    patch = _write(tmp_path, "change.diff", _new_file_diff({"mod.py": "def f():\n    pass\n"}))
    _, envelope = _scan(tmp_path, "--diff-from", str(patch))
    assert _unanalysed(envelope) == []
    patch.write_text(_removal("Legacy.cs", "class Old {}") + _new_file_diff({"src/main/java/Broken.java": "class Broken {\n"}))
    _, envelope = _scan(tmp_path, "--diff-from", str(patch))
    [message] = _unanalysed(envelope)
    assert "C#" in message and "Broken.java" in message


def test_lsp_verification_skips_jvm_rows_before_counting(tmp_path, monkeypatch):
    log = tmp_path / "calls"
    stub = _write(tmp_path, "lsp", f'#!/bin/sh\necho "$2" >> "{log}"\necho "no anchor"\n')
    stub.chmod(0o755)
    monkeypatch.setenv("SWB_DEAD_CODE_LSP_BIN", str(stub))
    row = lambda path: {"keep_class": "candidate", "kind": "class", "path": path, "line": 1, "symbol": "S"}
    rows = [row(f"A{i}.java") for i in range(MODULE.MAX_LSP_VERIFIES + 1)] + [row("mod.py")]
    warnings = []
    monkeypatch.delenv("GIT_DIR", raising=False)
    MODULE.lsp_verify(tmp_path, rows, warnings)
    assert log.read_text().splitlines() == [f"{tmp_path}/mod.py:1"]
    assert warnings == []


@pytest.mark.parametrize("rel, text", [
    ("src/A.java", '\\"""\n' * 40_000 + "\\"),
    ("src/A.java", '"' + '\\"' * 60_000),
    ("src/A.kt", '"' + '\\"' * 60_000),
    ("src/A.kt", '("${" + \'"a" \')' * 20_000),
    ("src/A.java", "class A {\n" + "void f() {}\n" * 30_000 + "}\n"),
    ("src/A.java", "class A {}\n" * 30_000),
    ("src/A.java", "class A { " + "void f() {} " * 30_000 + "}\n"),
    ("src/A.java", "// note\n" * 3_000 + "class A {} " * 10_000),
    ("src/A.kt", "fun a " * 40_000),
    ("lib/build.gradle", '"' + '\\"' * 60_000),
    ("lib/build.gradle", "alias(libs.plugins." + "spring" * 20_000),
], ids=[
    "java-text-block", "java-escaped-quotes", "kotlin-escaped-quotes", "kotlin-open-templates", "overloads",
    "same-name-types", "one-long-line", "long-comment-block", "kotlin-headerless-fun", "build-escaped-quotes",
    "version-catalog-alias",
])
def test_more_hostile_input_is_scanned_in_linear_time(tmp_path, rel, text):
    for i in range(3):
        _write(tmp_path, f"lib/src/main/java/x/Api{i}.java", LIB)
    _write(tmp_path, rel, text)
    proc = _run(["--root", str(tmp_path), "--funnel", "grep"], timeout=10)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("link", ["buildSrc", "build.gradle"])
def test_build_files_outside_the_root_are_not_read(tmp_path, link):
    outside = tmp_path / "outside"
    _write(outside, "build.gradle", "plugins { id 'maven-publish' }\n")
    root = tmp_path / "repo"
    _write(root, "src/main/java/x/Api.java", LIB)
    (root / link).symlink_to(outside if link == "buildSrc" else outside / "build.gradle")
    _, envelope = _scan(root)
    assert _find(envelope["data"]["candidates"], "Api")["keep_class"] == "candidate"


@pytest.mark.parametrize("rel, text", [
    ("src/A.java", "/**/class A{}\n" * 30_000),
    ("src/A.java", "// dead-code: keep x" + " " * 60_000 + "y\nclass A {}\n"),
    ("mod.py", "def f():  # dead-code: keep x" + " " * 60_000 + "y\n    pass\n"),
], ids=["code-after-comment", "jvm-marker-whitespace", "python-marker-whitespace"])
def test_long_comments_and_markers_are_scanned_in_linear_time(tmp_path, rel, text):
    _write(tmp_path, rel, text)
    proc = _run(["--root", str(tmp_path), "--funnel", "grep"], timeout=10)
    assert proc.returncode == 0, proc.stderr


def test_symlinked_convention_dir_is_not_walked(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    _write(outside, "a.gradle", "plugins { id 'maven-publish' }\n")
    root = tmp_path / "repo"
    _write(root, "src/main/java/x/Api.java", LIB)
    (root / "buildSrc").symlink_to(outside)
    seen = []
    real = MODULE._build_text
    monkeypatch.setattr(MODULE, "_build_text", lambda path, real_root: seen.append(path) or real(path, real_root))
    MODULE.scan_root(str(root), funnel="grep")
    assert not [p for p in seen if "buildSrc" in p.parts]


def test_code_line_after_a_block_comment_is_not_a_note():
    text = "/* dead-code: keep wrong */ class A {}\nclass B {}\n"
    defs = {d.name: d for d in MODULE.parse_text("src/A.java", ".java", text).defs}
    assert defs["A"].marker_reason and defs["B"].marker_reason is None


# ── Review regressions: live code must not read as dead ──────────────────────


def _kept(tmp_path, files, *names):
    rows = _rows(tmp_path, files)
    assert [n for n in names if n in rows and rows[n]["keep_class"] == "candidate"] == []
    return rows


@pytest.mark.parametrize("folder", ["resources", "java"])
def test_source_set_rule_leaves_other_languages_alone(tmp_path, folder):
    assert MODULE._is_test_path(f"src/app/{folder}/tests/test_thing.py")
    assert MODULE._is_test_path(f"src/api/{folder}/user.test.ts")
    assert not MODULE._is_test_path(f"src/integrationTest/{folder}/helper.py")


def test_annotation_members_are_kept(tmp_path):
    _kept(tmp_path, {"src/main/java/Phone.java": """public @interface Phone {
    String value();
    String message() default "bad";
}
class Use { @Phone("x") String f; public static void main(String[] a) {} }
"""}, "value", "message")


def test_name_convention_types_are_kept(tmp_path):
    _kept(tmp_path, {
        "src/main/java/R.java": "class UserRepositoryImpl implements UserRepositoryCustom {}\n",
        "src/main/java/db/V2__Backfill.java": "class V2__Backfill extends BaseJavaMigration {}\n",
        "src/main/kotlin/E.kt": "class Element { companion object Factory { fun create() = 1 } }\nval x = Element.create()\n",
    }, "UserRepositoryImpl", "V2__Backfill", "Factory")


def test_generated_code_callees_are_kept(tmp_path):
    _kept(tmp_path, {
        "src/main/java/M.java": "@Mapper interface M { default String formatDate(Object d) { return null; } }\n",
        "src/main/java/O.java": "@Builder class Order { public static class OrderBuilder {} }\n",
    }, "formatDate", "OrderBuilder")


def test_bean_accessors_and_jdk_callbacks_are_kept(tmp_path):
    rows = _kept(tmp_path, {"src/main/java/Dto.java": """class Dto {
    int getOffset() { return 1; }
    String getURL() { return ""; }
    void setDataSource(Object d) {}
    public String toString() { return ""; }
    public void run() {}
    public static void premain(String a) {}
    int getAt(int i) { return i; }
    void setBoth(int a, int b) {}
}
"""}, "getOffset", "getURL", "setDataSource", "toString", "run", "premain")
    assert rows["getAt"]["keep_class"] == rows["setBoth"]["keep_class"] == "candidate"


@pytest.mark.parametrize("before", [
    "import a.b.C\n", "val s = \"x\"\n", "fun a() = \"x\"\n", "private val t = 1\n",
], ids=["import", "property", "expression-body", "private-property"])
def test_kotlin_marker_is_read_after_any_statement(tmp_path, before):
    rows = _rows(tmp_path, {"src/main/kotlin/a.kt": before + "// dead-code: keep jni\nfun entry() {}\n"})
    assert (rows["entry"]["keep_class"], rows["entry"]["keep_reason"]) == ("justified", "jni")


def test_marker_between_annotation_and_method_is_read(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/A.java": "class A {\n @Deprecated\n // dead-code: keep ops\n void go() {}\n}\n"})
    assert rows["go"]["keep_class"] == "justified"


@pytest.mark.parametrize("before", [
    "class P {\n var x = 1\n  private set\n}\n",
    "class X private constructor()\n",
    "import lib.internal.Thing\n",
    "package x.internal\n",
], ids=["private-set", "private-constructor", "import-internal", "package-internal"])
def test_kotlin_visibility_does_not_leak_into_the_next_declaration(tmp_path, before):
    row = _api_class(tmp_path, {"lib/build.gradle": "plugins { id 'maven-publish' }\n"},
                     before + "class Api\n", "lib/src/main/kotlin/x/Api.kt")
    assert row["keep_reason"] == "exported API"


@pytest.mark.parametrize("build_files", [
    {"gradle/publishing.gradle": "apply plugin: 'maven-publish'\n",
     "lib/build.gradle": 'apply from: "$rootDir/gradle/publishing.gradle"\n'},
    {"lib/build.gradle": "plugins {\n id 'maven-publish'\n id 'org.springframework.boot'\n}\nbootJar { enabled = false }\n"},
], ids=["shared-script", "boot-starter"])
def test_more_published_library_layouts(tmp_path, build_files):
    assert _api_class(tmp_path, build_files)["keep_reason"] == "exported API"


@pytest.mark.parametrize("rel", [
    "src/main/resources/application.conf", "src/main/resources/p.bpmn", "src/main/resources/v.fxml",
    "src/main/resources/templates/t.html", "web/page.jsp", "conf/routes", "src/main/resources/META-INF/dubbo/a.Filter",
    "reflect-config.json", "src/main/resources/com/x/port/out/Mapper.xml",
])
def test_more_wiring_files_count_as_uses(tmp_path, rel):
    rows = _rows(tmp_path, {"src/main/java/Handler.java": "class Handler {}\n", rel: "a.Handler\n"})
    assert "Handler" not in rows


def test_package_json_is_still_a_manifest_next_to_java(tmp_path):
    rows = _rows(tmp_path, {
        "src/main/java/A.java": "class A {}\n",
        "package.json": '{"bin": "cli.js"}\n',
        "cli.js": "function boot() {}\n",
    })
    assert rows["boot"]["keep_class"] == "safe-keep"


def test_escaped_quote_char_literal_parses():
    text = "class A {\n void a() { in('\\'', '\"', '{'); }\n}\n"
    assert not MODULE.parse_text("src/A.java", ".java", text).unparsed


def test_oversized_jvm_file_is_reported_not_parsed():
    text = "class A {}\n// " + "x" * MODULE.JVM_MAX_PARSE_CHARS
    record = MODULE.parse_text("src/A.java", ".java", text)
    assert record.unparsed and record.defs == []


def test_shebang_script_removals_keep_dollar_names_whole(tmp_path):
    _write(tmp_path, "tool", "#!/bin/sh\n")
    scope = MODULE.derive_scope(_removal("tool", 'echo "$helper"'), tmp_path)
    assert scope.removed_idents == {"echo", "$helper"}


def test_many_setters_are_scanned_in_linear_time(tmp_path):
    _write(tmp_path, "src/A.java", "class A {\n" + "void setA(int a) {}\n" * 40_000 + "}\n")
    proc = _run(["--root", str(tmp_path), "--funnel", "grep"], timeout=10)
    assert proc.returncode == 0, proc.stderr


def test_source_code_under_meta_inf_is_still_source(tmp_path):
    rows = _rows(tmp_path, {
        "web/widget.js": "function initWidget() {}\n",
        "META-INF/resources/js/boot.js": "initWidget();\nfunction staleBoot() {}\n",
    })
    assert "initWidget" not in rows and rows["staleBoot"]["keep_class"] == "candidate"


def test_kotlin_bean_accessor_functions_are_kept(tmp_path):
    _kept(tmp_path, {"src/main/kotlin/a.kt": """class Dto(private val displayName: String) {
    fun getDisplayName() = displayName
    fun setRate(r: Int) {}
}
"""}, "getDisplayName", "setRate")


def test_fun_interface_keeps_its_annotations_and_marker(tmp_path):
    rows = _rows(tmp_path, {
        "src/main/kotlin/a.kt": "@Keep fun interface Handler { fun handle() }\n",
        "src/main/kotlin/b.kt": "// dead-code: keep spi\n@Deprecated\nfun interface Spi { fun go() }\n",
    })
    assert (rows["Handler"]["keep_class"], rows["Spi"]["keep_class"]) == ("safe-keep", "justified")


def test_boot_jar_disabled_in_block_form(tmp_path):
    gradle = "plugins {\n id 'maven-publish'\n id 'org.springframework.boot'\n}\nbootJar {\n    enabled = false\n}\n"
    assert _api_class(tmp_path, {"lib/build.gradle": gradle})["keep_reason"] == "exported API"


@pytest.mark.parametrize("modifier", [
    "const", "expect", "actual", "inner", "companion", "noinline", "crossinline", "lateinit", "infix",
])
def test_every_kotlin_modifier_keeps_the_annotation(tmp_path, modifier):
    rows = _rows(tmp_path, {"src/main/kotlin/a.kt": f"@Keep {modifier} fun handler() {{}}\n"})
    assert rows["handler"]["keep_class"] == "safe-keep"


@pytest.mark.parametrize("rel, line", [
    ("src/A.java", "void setA(]\n"), ("src/A.kt", "fun setA(]\n"),
    ("src/A.java", "void setA(@()\n"), ("src/A.kt", "fun setA(@()\n"),
    ("src/A.java", "void setA(@a.()\n"),
])
def test_mismatched_brackets_after_setters_are_scanned_in_linear_time(tmp_path, rel, line):
    _write(tmp_path, rel, "class A {\n" + line * 40_000 + "}\n")
    proc = _run(["--root", str(tmp_path), "--funnel", "grep"], timeout=10)
    assert proc.returncode == 0, proc.stderr


# ── Real-repository findings ─────────────────────────────────────────────────


@pytest.mark.parametrize("rel, header, reason", [
    ("src/main/java/x/P.java", "// Generated by the protocol buffer compiler.  DO NOT EDIT!\n", "generated code"),
    ("src/main/java/x/T.java", "/**\n * Autogenerated by Thrift. DO NOT EDIT\n */\n", "generated code"),
    ("www/vendor/bundle/gems/g/ext/S.java", "", "vendored code"),
])
def test_generated_and_vendored_jvm_code_is_kept(tmp_path, rel, header, reason):
    rows = _rows(tmp_path, {rel: header + "class Thing {\n    void clearField() {}\n}\n"})
    assert {r["keep_reason"] for r in rows.values()} == {reason}


def test_a_do_not_edit_comment_inside_the_body_is_not_a_generated_header(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/x/A.java": "class A {\n    // DO NOT EDIT the order\n    void f() {}\n}\n"})
    assert rows["f"]["keep_class"] == "candidate"


def test_default_caps_are_higher_for_jvm_and_reference_files_only(tmp_path):
    for i in range(MODULE.DEFAULT_MAX_FILES + 1):
        (tmp_path / f"C{i}.java").write_text("")
    _, envelope = _scan(tmp_path)
    assert envelope["status"] == "ok"
    for i in range(MODULE.DEFAULT_MAX_FILES + 1):
        (tmp_path / f"m{i}.py").write_text("")
    _, envelope = _scan(tmp_path)
    assert envelope["status"] == "partial"


def test_rest_exported_repository_methods_are_kept(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/x/R.java":
        "@RepositoryRestResource\ninterface R { Object findByName(String n); }\n"})
    assert rows["findByName"]["keep_reason"] == "served over HTTP by Spring Data REST"


@pytest.mark.parametrize("ext", ["ftlh", "ftlx"])
def test_spring_boot_freemarker_suffixes_are_references(tmp_path, ext):
    rows = _rows(tmp_path, {"src/main/java/x/Fmt.java": "class Fmt { String rupiah(int v) { return \"\"; } }\n",
                            f"src/main/resources/templates/i.{ext}": "${fmt.rupiah(1)} Fmt\n"})
    assert "rupiah" not in rows


@pytest.mark.parametrize("template", [
    '"${a.joinToString { "x" }}"', '"${if (x) { "a" } else { "b" }}"', '"${m.getOrElse(k) { "none" }}"',
])
def test_template_blocks_containing_strings_parse(template):
    record = MODULE.parse_text("src/A.kt", ".kt", f"class A {{\n    val s = {template}\n    fun real() {{}}\n}}\n")
    assert not record.unparsed and [d.name for d in record.defs] == ["A", "real"]


def test_a_java_package_named_vendor_is_not_vendored_code(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/com/acme/vendor/V.java": "class VendorService {}\n"})
    assert rows["VendorService"]["keep_class"] == "candidate"


def test_reference_records_keep_only_names_jvm_files_declare(tmp_path, monkeypatch):
    _write(tmp_path, "src/A.java", "class Alpha {}\n")
    _write(tmp_path, "data.json", '{"Alpha": "noise1", "noise2": "noise3"}\n')
    seen = {}
    real = MODULE.classify
    monkeypatch.setattr(MODULE, "classify", lambda records, entries: seen.update(
        {r.relpath: r.idents for r in records}) or real(records, entries))
    MODULE.scan_root(str(tmp_path), funnel="grep")
    assert seen["data.json"] == {"Alpha"}


def test_a_shared_publish_script_covers_only_modules_that_name_it(tmp_path):
    rows = _rows(tmp_path, {
        "gradle/publish.gradle": "apply plugin: 'maven-publish'\n",
        "sdk/build.gradle": 'apply from: "$rootDir/gradle/publish.gradle"\n',
        "sdk/src/main/java/x/Sdk.java": "public class Sdk {}\n",
        "domain/build.gradle": "plugins { id 'java-library' }\n",
        "domain/src/main/java/x/Domain.java": "public class Domain {}\n",
    })
    assert (rows["Sdk"]["keep_class"], rows["Domain"]["keep_class"]) == ("safe-keep", "candidate")


@pytest.mark.parametrize("tool_dir", [".idea", ".gradle", ".vscode", ".settings"])
def test_tool_metadata_is_not_a_reference(tmp_path, tool_dir):
    rows = _rows(tmp_path, {"src/main/java/x/Legacy.java": "class Legacy {}\n",
                            f"{tool_dir}/workspace.xml": '<f path="Legacy.java"/> Legacy\n'})
    assert rows["Legacy"]["keep_class"] == "candidate"


@pytest.mark.parametrize("ext", ["mustache", "peb", "jte", "kte", "tag", "tagx", "tpl", "jelly", "graphqls", "drl"])
def test_template_and_wiring_formats_are_references(tmp_path, ext):
    rows = _rows(tmp_path, {"src/main/java/x/View.java": "class View { String title() { return \"\"; } }\n",
                            f"src/main/resources/page.{ext}": "{{title}} View\n"})
    assert "title" not in rows


def test_many_annotations_and_declarators_parse_in_linear_time():
    text = "class A { " + "@Deprecated " * 20000 + "int a" + ",a" * 20000 + "; }\n"
    started = time.monotonic()
    assert not MODULE.parse_text("src/A.java", ".java", text).unparsed
    assert time.monotonic() - started < 3


def test_common_method_names_classify_without_rescanning_every_file():
    records = [MODULE.parse_text(f"src/C{n}.java", ".java", f"class C{n} {{ void execute() {{}} void g() {{ execute(); }} }}\n")
               for n in range(6000)]
    started = time.monotonic()
    MODULE.classify(records, MODULE.EntryPoints())
    assert time.monotonic() - started < 3


def _by_name(ext, text):
    record = MODULE.parse_text(f"src/A{ext}", ext, text)
    assert not record.unparsed
    return {d.name: d for d in record.defs}


@pytest.mark.parametrize("annotation", ["Observes", "ObservesAsync", "Disposes"])
@pytest.mark.parametrize("path, source", [
    ("src/main/java/x/Boot.java", "class Boot { void onStart(@%s StartupEvent ev) {} }\n"),
    ("src/main/kotlin/x/Boot.kt", "class Boot { fun onStart(@%s ev: StartupEvent) {} }\n"),
])
def test_cdi_parameter_annotations_keep_the_method(tmp_path, annotation, path, source):
    rows = _rows(tmp_path, {path: source % annotation})
    assert rows["onStart"]["keep_class"] == "safe-keep" and rows["Boot"]["keep_class"] == "safe-keep"


@pytest.mark.parametrize("alias", ["vanniktechPublish", "nexusPublish", "maven.publish"])
def test_camel_case_publish_aliases_mark_a_library(tmp_path, alias):
    rows = _rows(tmp_path, {"build.gradle.kts": f"plugins {{ alias(libs.plugins.{alias}) }}\n",
                            "src/main/java/x/Api.java": "public class Api {}\n"})
    assert rows["Api"]["keep_class"] == "safe-keep"


@pytest.mark.parametrize("header", [
    "/*\n  THIS FILE IS GENERATED. DO NOT EDIT.\n*/\n",
    "/*\n  Copyright Acme\n  DO NOT EDIT\n*/\n",
    "// Generated from Expr.g4 by ANTLR 4.13.1\n",
])
def test_generated_headers_of_other_shapes(tmp_path, header):
    rows = _rows(tmp_path, {"src/main/java/x/G.java": header + "class G {}\n"})
    assert rows["G"]["keep_class"] == "safe-keep"


@pytest.mark.parametrize("ext", ["jspf", "jrxml", "hbs", "handlebars", "zul", "tf"])
def test_more_template_and_wiring_formats_are_references(tmp_path, ext):
    rows = _rows(tmp_path, {"src/main/java/x/Handler.java": "class Handler {}\n", f"infra/main.{ext}": "Handler\n"})
    assert "Handler" not in rows


def test_an_annotated_java_constructor_keeps_its_type(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/x/Svc.java": "class Svc { @Inject Svc(Repo r) {} }\n"})
    assert rows["Svc"]["keep_class"] == "safe-keep"


@pytest.mark.parametrize("root", ["src/com/acme", "java/com/acme"])
@pytest.mark.parametrize("package", ["out", "build", "target", "dist", "coverage"])
def test_package_names_below_flat_source_layouts_are_scanned(tmp_path, root, package):
    rows = _rows(tmp_path, {f"{root}/core/Money.java": "class Money {}\n",
                            f"{root}/port/{package}/Gateway.java": "class Gateway { Money price; }\n"})
    assert "Money" not in rows and "Gateway" in rows


@pytest.mark.parametrize("source_set", ["integrationTests", "functionalTests"])
def test_plural_test_source_sets_are_tests(source_set):
    assert MODULE._is_test_path(f"src/{source_set}/java/x/Helper.java")


def test_an_oversized_build_file_is_not_lexed_and_keeps_the_public_api(tmp_path, monkeypatch):
    monkeypatch.setattr(MODULE, "JVM_MAX_PARSE_CHARS", 100)
    _write(tmp_path, "build.gradle", "// " + "x" * 200 + "\n")
    _write(tmp_path, "src/main/java/x/Api.java", "public class Api {}\n")
    [row] = MODULE.scan_root(str(tmp_path), funnel="grep")["data"]["candidates"]
    assert row["keep_class"] == "safe-keep"


def test_a_kotlin_settings_script_is_not_shared_build_logic():
    assert not MODULE._is_shared_build_logic(Path("settings.gradle.kts"))


def test_non_ascii_names_are_one_identifier(tmp_path):
    rows = _rows(tmp_path, {"src/main/java/x/Éclair.java": "class Éclair {}\n",
                            "src/main/java/x/Main.java": "class Main { Éclair e; }\n"})
    assert "Éclair" not in rows and "É" not in rows


def test_a_dollar_template_in_the_same_file_is_a_use(tmp_path):
    rows = _rows(tmp_path, {"src/main/kotlin/x/A.kt": 'private object BuildTag\nfun main() { println("app/$BuildTag") }\n'})
    assert "BuildTag" not in rows


def test_package_segments_are_not_java_modifiers():
    hit = _by_name(".java", "class A { public com.acme.internal.Handle open() { return null; } }\n")["open"]
    assert hit.exported


def test_a_secondary_constructor_does_not_open_the_previous_nested_class(tmp_path):
    rows = _rows(tmp_path, {"src/main/kotlin/x/Outer.kt": (
        "class Outer {\n    private class Key(val a: Int)\n    constructor(x: Int) { println(Key(x)) }\n}\n")})
    assert "Key" not in rows


@pytest.mark.parametrize("header", ["class A constructor(x: Int)", "class A<T> constructor(x: T)",
                                    "class A @Inject constructor(x: Int)"])
def test_primary_constructors_still_own_their_body(header):
    defs = _by_name(".kt", header + " {\n    fun inside() {}\n}\n")
    assert defs["inside"].kind == "method"


def test_diff_mode_names_an_unparsed_unchanged_file_that_uses_a_removed_name(tmp_path):
    _write(tmp_path, "src/main/java/x/Broken.java", "class Broken { void gone() { \n")
    _write(tmp_path, "src/main/java/x/Caller.java", "class Caller {}\n")
    diff = _removal("src/main/java/x/Caller.java", "    void call() { gone(); }")
    patch = _write(tmp_path, "change.diff", diff)
    warnings = _scan(tmp_path, "--diff-from", str(patch))[1]["warnings"]
    assert any("Broken.java" in w["message"] for w in warnings)
