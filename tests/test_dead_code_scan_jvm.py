"""Java and Kotlin coverage for bin/swe-workbench-dead-code-scan."""

from __future__ import annotations

from test_dead_code_scan_script import _find, _load_module, _scan, _write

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
