"""Contract tests for the swe-workbench <-> Pi Coding Agent frontmatter boundary (issue #605)
and, below, the guard/hint event-translation boundary.

ADR-0001's runtime adapter (pi/) reads agents/*.md, skills/*/SKILL.md, and commands/*.md
frontmatter through Pi's own YAML parser — which is strict. scripts/validate.py's
parse_frontmatter() is a hand-rolled, lenient parser: it accepted agents/architect.md's
former `description: ...existing code: authoring an ADR...` line (a colon-space inside a
plain scalar), which a real YAML 1.1/1.2 parser rejects outright (mapping values are not
allowed here). That divergence would have made Pi fail to load the agent silently — this
module is the anti-drift gate ADR-0001 promised for that coupling; it must go RED before a
future frontmatter edit can break Pi, not after.

Ratchet shape follows tests/test_agent_model_tiers.py: module-level dict/set literals record
what this repo's frontmatter currently uses. A new key/tool/skill only trips a test once
*this repo* writes it into a file — keeping the gate open-world per
docs/ci-validation.md §1, rather than a closed-form schema.
"""

import difflib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import validate
from conftest import _CLEAN_ENV

ROOT = Path(__file__).parent.parent
AGENTS_DIR = ROOT / "agents"
SKILLS_DIR = ROOT / "skills"
COMMANDS_DIR = ROOT / "commands"
SHARED_DIR = ROOT / "shared"
EXTENSIONS_DIR = ROOT / "pi" / "extensions"
HOOKS_DIR = ROOT / "hooks"
PI_EXTENSIONS_INDEX = ROOT / "pi" / "extensions" / "index.ts"
DISPATCH_PROFILE_TS = EXTENSIONS_DIR / "dispatch-profile.ts"


_PI_YAML_CORE_SCALAR_TAGS = frozenset(
    {
        "tag:yaml.org,2002:bool",
        "tag:yaml.org,2002:int",
        "tag:yaml.org,2002:float",
        "tag:yaml.org,2002:timestamp",
    }
)


class PiCompatibleYamlLoader(yaml.SafeLoader):
    yaml_implicit_resolvers = {
        initial: [
            resolver
            for resolver in resolvers
            if resolver[0] not in _PI_YAML_CORE_SCALAR_TAGS
        ]
        for initial, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


PiCompatibleYamlLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)
PiCompatibleYamlLoader.add_implicit_resolver(
    "tag:yaml.org,2002:int",
    re.compile(r"^(?:0o[0-7]+|[-+]?[0-9]+|0x[0-9a-fA-F]+)$"),
    list("+-0123456789"),
)
PiCompatibleYamlLoader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(
        r"^(?:[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)|"
        r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)[eE][-+]?[0-9]+|"
        r"[-+]?(?:\.[0-9]+|[0-9]+\.[0-9]*))$"
    ),
    list("+-.0123456789"),
)

# Transcribed byte-for-byte from `substituteArgs`'s replacement regex in
# @earendil-works/pi-coding-agent@0.84.3's dist/core/prompt-templates.js (also present,
# unchanged, on that package's `src/core/prompt-templates.ts` at the same pin). Re-diff this
# against the installed package (`grep -n substituteArgs node_modules/@earendil-works/
# pi-coding-agent/dist/core/prompt-templates.js`) whenever the root `package.json`'s
# peerDependencies bump changes the pin — the alternation is what silently eats `$0`:
# the final `\$(...|\d+)` branch matches any `$<digits>`, including `$0`, and the
# matched substring is replaced with `args[-1] ?? ""` — i.e. the empty string, since no
# template is ever invoked with a 0th positional arg. `$(0)` is the portable escape: it is
# valid awk (an expression field reference `$(0)` means the same thing as `$0`) but does not
# match this regex, so Pi's substitution passes it through untouched.
PI_SUBSTITUTE_ARGS_RE = re.compile(
    r"\$\{(\d+|ARGUMENTS|@):-([^}]*)\}|\$\{@:(\d+)(?::(\d+))?\}|\$(ARGUMENTS|@|\d+)"
)

# The complete key vocabulary agents/*.md frontmatter uses today. A new key (e.g. a future
# Phase 7 `pi:` override block) must be added here deliberately, not discovered by CI red.
FRONTMATTER_KEYS = {"name", "description", "model", "effort", "tools", "skills"}

# Union of every agents/*.md `model:` value. Mirrors model-policy.ts's KNOWN_MODEL_TIERS — a new
# tier value on disk not also added to that module's MODEL_POLICY would resolve to nothing
# for every provider, silently falling back to the parent's model with zero signal.
MODEL_TIERS = {"haiku", "sonnet", "opus"}

# Union of every agents/*.md `effort:` value — not the full KNOWN_EFFORTS type space, just what's
# actually on disk today (every agent uses its tier's DEFAULT_TIER_EFFORT). Mirrors MODEL_TIERS:
# a new effort value on disk not also covered by MODEL_POLICY's exhaustive per-cell map would be
# unreachable, since every cell already covers all 5 known efforts by construction.
EFFORTS = {"high", "xhigh"}

# Union of every comma-separated token across all agents/*.md `tools:` lines. Grows only
# when an agent's frontmatter is edited to grant a new tool — not on every agent edit.
TOOL_TOKENS = {
    "Bash",
    "Edit",
    "Glob",
    "Grep",
    "Read",
    "Skill",
    "WebFetch",
    "Write",
}

# Union of every `swe-workbench:<id>` entry across all agents/*.md `skills:` blocks.
SKILL_IDS = {
    "swe-workbench:language-typescript",
    "swe-workbench:principle-accessibility",
    "swe-workbench:principle-api-design",
    "swe-workbench:principle-clean-architecture",
    "swe-workbench:principle-clean-code",
    "swe-workbench:principle-code-review",
    "swe-workbench:principle-communication",
    "swe-workbench:principle-concurrency",
    "swe-workbench:principle-cost-awareness",
    "swe-workbench:principle-data-modeling",
    "swe-workbench:principle-ddd",
    "swe-workbench:principle-design-patterns",
    "swe-workbench:principle-distributed-systems",
    "swe-workbench:principle-error-handling",
    "swe-workbench:principle-event-driven",
    "swe-workbench:principle-observability",
    "swe-workbench:principle-performance",
    "swe-workbench:principle-postmortem",
    "swe-workbench:principle-product-design",
    "swe-workbench:principle-refactoring",
    "swe-workbench:principle-release-engineering",
    "swe-workbench:principle-resiliency",
    "swe-workbench:principle-security",
    "swe-workbench:principle-solid",
    "swe-workbench:principle-tdd",
    "swe-workbench:principle-testing",
    "swe-workbench:principle-version-control",
}

# Commands that declare plan-phase (docs/pi-plan-mode.md) by carrying PHASE_MARKER
# right after their frontmatter; this list is the single inventory the two-direction ratchet pins.
PHASE_ARMED_COMMANDS = [
    "architect", "audit-codebase", "bump-stack", "capture", "debug", "design", "document",
    "extend", "hotfix", "implement", "migrate", "refactor",
]
PHASE_MARKER = "<!-- swb-phase: plan -->"


def _frontmatter_files():
    """Every file in the plan's Pi-relevant scope that may carry a --- frontmatter block."""
    files = list(AGENTS_DIR.glob("*.md"))
    files += list(SKILLS_DIR.glob("*/SKILL.md"))
    files += list(COMMANDS_DIR.glob("*.md"))
    files += list(SHARED_DIR.rglob("*.md"))
    return sorted(files)


def _frontmatter_block(path):
    """Return the raw text between the opening and closing '---' markers, or None.

    Mirrors validate.parse_frontmatter's own delimiter-finding logic so both parsers see
    exactly the same substring — the only fair way to compare "does this parse" and
    "what keys does this produce" across the two implementations.
    """
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return None
    end = text.find("\n---\n", 3)
    if end == -1:
        end = text.find("\n---", 3)
    if end == -1:
        return None
    return text[3:end]


def _body_after_frontmatter(path):
    """Return (body, body_start_line): the body Pi's own parseFrontmatter would hand to
    substituteArgs, and the 1-indexed line in the original file where that body's first
    character lives (post-normalization, pre-strip) — so callers can report accurate line
    numbers for matches found inside `body`, which has leading/trailing whitespace stripped
    and so cannot be offset from directly by counting its own newlines alone.

    Mirrors dist/utils/frontmatter.js's extractFrontmatter exactly (source at
    @earendil-works/pi-coding-agent@0.84.3): normalize newlines ('\\r\\n' then '\\r' -> '\\n',
    same as Pi's normalizeNewlines) before any offset math, find the closing '---' via
    indexOf from index 3, slice from 4 chars past that match, then strip(). Do NOT reuse
    _frontmatter_block's delimiter logic here — it requires an exact '\\n---\\n' match and
    never trims, which leaves an extra leading '\\n' in the body for every file using the
    standard '---\\n\\n<body>' shape.
    """
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---"):
        return text, 1
    end = text.find("\n---", 3)
    if end == -1:
        return text, 1
    raw_body = text[end + 4 :]
    stripped = raw_body.strip()
    leading_offset = raw_body.index(stripped) if stripped else len(raw_body)
    body_start_line = text.count("\n", 0, end + 4 + leading_offset) + 1
    return stripped, body_start_line


def test_all_frontmatter_is_strict_yaml_parseable():
    failures = []
    for path in _frontmatter_files():
        block = _frontmatter_block(path)
        if block is None:
            continue
        try:
            yaml.safe_load(block)
        except yaml.YAMLError as e:
            failures.append(f"{path.relative_to(ROOT)}: {e}")
    assert not failures, (
        "frontmatter block(s) fail strict YAML parsing — Pi's real parser would reject "
        "these (a lenient hand-rolled parser accepting them is not enough):\n"
        + "\n".join(f"  {f}" for f in failures)
    )


def test_strict_skill_descriptions_follow_pi_contract():
    failures = []
    for path in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        block = _frontmatter_block(path)
        try:
            frontmatter = yaml.load(block, Loader=PiCompatibleYamlLoader) if block is not None else None
        except yaml.YAMLError as error:
            failures.append(f"{path.relative_to(ROOT)}: {error}")
            continue
        description = frontmatter.get("description") if isinstance(frontmatter, dict) else None
        if not isinstance(description, str) or not description.strip():
            failures.append(f"{path.relative_to(ROOT)}: description must be a nonblank string")
            continue
        description_length = len(description.encode("utf-16-le", "surrogatepass")) // 2
        if description_length > 1024:
            failures.append(
                f"{path.relative_to(ROOT)}: description exceeds 1024 UTF-16 units "
                f"({description_length})"
            )
    assert not failures, "Pi skill description contract violations:\n" + "\n".join(failures)


@pytest.mark.parametrize("description", ["0b101", "1_000", "2026-08-22", "12:34:56"])
def test_pi_loader_keeps_pi_string_scalars_as_strings(description):
    frontmatter = yaml.load(f"description: {description}\n", Loader=PiCompatibleYamlLoader)

    assert frontmatter["description"] == description


@pytest.mark.parametrize("description", ["0o755", ".nan"])
def test_pi_loader_resolves_pi_non_string_scalars(description):
    frontmatter = yaml.load(f"description: {description}\n", Loader=PiCompatibleYamlLoader)

    assert not isinstance(frontmatter["description"], str)


@pytest.mark.parametrize("description", ["yes", "no", "on", "off"])
def test_strict_skill_descriptions_accept_pi_boolean_like_strings(monkeypatch, tmp_path, description):
    skills_dir = tmp_path / "skills"
    skill_md = skills_dir / "my-skill" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text(
        f"---\nname: my-skill\ndescription: {description}\n---\n", encoding="utf-8"
    )
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    monkeypatch.setitem(globals(), "SKILLS_DIR", skills_dir)

    test_strict_skill_descriptions_follow_pi_contract()


@pytest.mark.parametrize("description", ["true", "false"])
def test_strict_skill_descriptions_reject_pi_boolean_scalars(monkeypatch, tmp_path, description):
    skills_dir = tmp_path / "skills"
    skill_md = skills_dir / "my-skill" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text(
        f"---\nname: my-skill\ndescription: {description}\n---\n", encoding="utf-8"
    )
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    monkeypatch.setitem(globals(), "SKILLS_DIR", skills_dir)

    with pytest.raises(AssertionError, match="description must be a nonblank string"):
        test_strict_skill_descriptions_follow_pi_contract()


def test_strict_skill_descriptions_accept_unpaired_yaml_surrogates(monkeypatch, tmp_path):
    skills_dir = tmp_path / "skills"
    skill_md = skills_dir / "my-skill" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text(
        '---\nname: my-skill\ndescription: "\\uD800"\n---\n', encoding="utf-8"
    )
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    monkeypatch.setitem(globals(), "SKILLS_DIR", skills_dir)

    try:
        test_strict_skill_descriptions_follow_pi_contract()
    except UnicodeEncodeError as error:
        pytest.fail(f"Pi-valid unpaired surrogate raised {error}")


def test_strict_and_lenient_parsers_agree_on_keys():
    """The only assertion that catches lenient-accepts / strict-rejects key drift.

    Schema conformance is not the gate here — key-set agreement between validate.py's
    hand-rolled parser and a real YAML parser is, since that is the one property that can
    silently diverge without either parser raising.
    """
    mismatches = []
    for path in _frontmatter_files():
        block = _frontmatter_block(path)
        if block is None:
            continue
        try:
            strict = yaml.safe_load(block)
        except yaml.YAMLError:
            continue  # reported by test_all_frontmatter_is_strict_yaml_parseable
        if not isinstance(strict, dict):
            continue
        strict_keys = {str(k).lower() for k in strict.keys()}
        lenient = validate.parse_frontmatter(path)
        lenient_keys = set(lenient.keys()) if lenient is not None else set()
        if strict_keys != lenient_keys:
            mismatches.append(
                f"{path.relative_to(ROOT)}: strict={sorted(strict_keys)} "
                f"lenient={sorted(lenient_keys)}"
            )
    assert not mismatches, (
        "strict (PyYAML) and lenient (validate.parse_frontmatter) parsers disagree on "
        "frontmatter keys — one accepts something the other doesn't:\n"
        + "\n".join(f"  {m}" for m in mismatches)
    )


def test_agent_frontmatter_keys_are_inventoried():
    on_disk = set()
    for path in sorted(AGENTS_DIR.glob("*.md")):
        fm = validate.parse_frontmatter(path)
        assert fm is not None, f"{path} has no parseable frontmatter"
        on_disk |= set(fm.keys())
    assert on_disk == FRONTMATTER_KEYS, (
        "agents/*.md frontmatter keys have drifted from the inventory — "
        f"only on disk: {sorted(on_disk - FRONTMATTER_KEYS)}, "
        f"only in FRONTMATTER_KEYS: {sorted(FRONTMATTER_KEYS - on_disk)}"
    )


def test_tool_tokens_and_skill_ids_are_inventoried():
    tool_tokens = set()
    skill_ids = set()
    for path in sorted(AGENTS_DIR.glob("*.md")):
        fm = validate.parse_frontmatter(path)
        assert fm is not None, f"{path} has no parseable frontmatter"
        tools = fm.get("tools")
        if tools:
            tool_tokens |= {t.strip() for t in tools.split(",")}
        skills = fm.get("skills")
        if isinstance(skills, list):
            skill_ids |= {s for s in skills if s.startswith("swe-workbench:")}
    assert tool_tokens == TOOL_TOKENS, (
        "agents/*.md tool tokens have drifted from the inventory — "
        f"only on disk: {sorted(tool_tokens - TOOL_TOKENS)}, "
        f"only in TOOL_TOKENS: {sorted(TOOL_TOKENS - tool_tokens)}"
    )
    assert skill_ids == SKILL_IDS, (
        "agents/*.md skill ids have drifted from the inventory — "
        f"only on disk: {sorted(skill_ids - SKILL_IDS)}, "
        f"only in SKILL_IDS: {sorted(SKILL_IDS - skill_ids)}"
    )


def test_model_tiers_are_inventoried():
    tiers = set()
    for path in sorted(AGENTS_DIR.glob("*.md")):
        fm = validate.parse_frontmatter(path)
        assert fm is not None, f"{path} has no parseable frontmatter"
        model = fm.get("model")
        if model:
            tiers.add(model)
    assert tiers == MODEL_TIERS, (
        "agents/*.md model tiers have drifted from the inventory — "
        f"only on disk: {sorted(tiers - MODEL_TIERS)}, "
        f"only in MODEL_TIERS: {sorted(MODEL_TIERS - tiers)}. A new tier value must also be "
        "added to model-policy.ts's KNOWN_MODEL_TIERS and MODEL_POLICY, or it silently "
        "resolves to nothing for every provider."
    )


def test_efforts_are_inventoried():
    efforts = set()
    for path in sorted(AGENTS_DIR.glob("*.md")):
        fm = validate.parse_frontmatter(path)
        assert fm is not None, f"{path} has no parseable frontmatter"
        effort = fm.get("effort")
        if effort:
            efforts.add(effort)
    assert efforts == EFFORTS, (
        "agents/*.md efforts have drifted from the inventory — "
        f"only on disk: {sorted(efforts - EFFORTS)}, "
        f"only in EFFORTS: {sorted(EFFORTS - efforts)}. A new effort value must also be "
        "added to model-policy.ts's KNOWN_EFFORTS, or it silently resolves to nothing for "
        "every provider."
    )


def test_phase_armed_commands_carry_exact_marker():
    for name in PHASE_ARMED_COMMANDS:
        path = COMMANDS_DIR / f"{name}.md"
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        assert lines[0] == "---", f"{path} does not open with a frontmatter block"
        closing = next(
            (i for i in range(1, len(lines)) if lines[i] == "---"), None
        )
        assert closing is not None, f"{path} frontmatter never closes"
        assert text.count(PHASE_MARKER) == 1, (
            f"{path} must carry the marker exactly once, "
            f"found {text.count(PHASE_MARKER)}"
        )
        assert lines[closing + 1] == "" and lines[closing + 2] == PHASE_MARKER, (
            f"{path} must carry {PHASE_MARKER!r} on its own line, one blank line after "
            "the closing frontmatter `---`"
        )


def test_neutral_commands_carry_no_phase_marker():
    armed = set(PHASE_ARMED_COMMANDS)
    offenders = [
        path.name
        for path in sorted(COMMANDS_DIR.glob("*.md"))
        if path.stem not in armed and "swb-phase" in path.read_text(encoding="utf-8")
    ]
    assert offenders == [], (
        "commands/*.md outside PHASE_ARMED_COMMANDS must contain no 'swb-phase' substring — "
        f"offenders: {offenders}. Arm a command by adding it to PHASE_ARMED_COMMANDS, not "
        "just by writing the marker."
    )


# ---------------------------------------------------------------------------
# phase-policy.ts domain module (docs/pi-plan-mode.md) — source pins plus a
# node-driver identity pin; the repo has no TS unit runner, so these carry the module.
# ---------------------------------------------------------------------------

PHASE_POLICY_TS = EXTENSIONS_DIR / "phase-policy.ts"


def test_phase_policy_is_sdk_free():
    """phase-policy.ts is the domain layer of the plan-phase feature: no Pi SDK reference at
    all, not even type-only — the adapter that consumes it owns everything touching Pi (same
    posture as model-policy.ts's own never-references pin below)."""
    text = PHASE_POLICY_TS.read_text(encoding="utf-8")
    # Raw substring, not import-form matching: any occurrence — static import, bare
    # side-effect import, or dynamic import() — means the domain layer reached the SDK.
    assert "@earendil-works" not in text, (
        "phase-policy.ts must not reference the Pi SDK in any form, not even as a type — it "
        "is pure domain data and pure functions only"
    )


def test_phase_marker_literal_single_source():
    """The marker extractPhase scans for and the marker the armed commands carry must be the
    same literal — this file's PHASE_MARKER constant is the single source of truth both are
    pinned against, so the module and the command files can never drift apart."""
    text = PHASE_POLICY_TS.read_text(encoding="utf-8")
    declared = re.search(r'export const PHASE_MARKER = "([^"]+)"', text)
    assert declared is not None, (
        "phase-policy.ts must declare PHASE_MARKER as an exported double-quoted string literal"
    )
    assert declared.group(1) == PHASE_MARKER, (
        f"phase-policy.ts's PHASE_MARKER ({declared.group(1)!r}) differs from this file's "
        f"({PHASE_MARKER!r}) — extractPhase would scan for a marker no command carries"
    )


def test_blocked_tools_pinned_to_edit_write():
    """The plan-phase blocked set is exactly Pi's lowercase edit/write tool names — pinned as
    a source literal so an addition, a removal, or a casing drift (Edit/Write are the Claude
    names; Pi's are lowercase) can none of them slip in silently."""
    text = PHASE_POLICY_TS.read_text(encoding="utf-8")
    declared = re.search(r"BLOCKED_TOOLS_IN_PLAN[^=]*= new Set\(\[(.*?)\]\)", text, re.DOTALL)
    assert declared is not None, "phase-policy.ts must declare BLOCKED_TOOLS_IN_PLAN as a Set literal"
    entries = re.findall(r'"([^"]+)"', declared.group(1))
    assert entries == ["edit", "write"], (
        f'BLOCKED_TOOLS_IN_PLAN must be exactly ["edit", "write"], found {entries!r}'
    )


def test_plans_dir_allowlist_pinned():
    """The plan gate's allowlist is the user-global plans dir: PLANS_HOME_RELATIVE_DIR's
    literal is pinned here (the same dir the plan/execute system sections tell the agent to
    persist plans under), isMutationBlocked's signature must take the target path and the
    resolved plans dir as separate parameters — that signature is what lets the adapter
    enforce containment per call instead of the module guessing at path resolution — and
    phase.ts must derive the dir from the homedir-anchored PLANS_HOME_RELATIVE_DIR literal,
    never the session cwd."""
    text = PHASE_POLICY_TS.read_text(encoding="utf-8")
    assert 'PLANS_HOME_RELATIVE_DIR = ".pi/agent/plans"' in text, (
        'PLANS_HOME_RELATIVE_DIR must be the literal ".pi/agent/plans" — the same dir the '
        "plan/execute system sections tell the agent to persist plans under"
    )
    signature = re.search(r"function isMutationBlocked\(([^)]*)\)", text, re.DOTALL)
    assert signature is not None, "phase-policy.ts must declare function isMutationBlocked"
    params = [p.strip().split(":")[0] for p in signature.group(1).split(",")]
    assert {"targetPath", "plansDir"} <= set(params), (
        f"isMutationBlocked's parameters must include targetPath and plansDir, found {params!r}"
    )
    adapter_text = PHASE_TS.read_text(encoding="utf-8")
    assert 'join(homedir(), ...PLANS_HOME_RELATIVE_DIR.split("/"))' in adapter_text, (
        "phase.ts must anchor the plans dir to the user's home via the PLANS_HOME_RELATIVE_DIR "
        "literal — never to the session cwd or the plugin install root (and never a bare-specifier "
        "value import such as the SDK's getAgentDir helper)"
    )
    assert "PLANS_RELATIVE_DIR" not in text and "PLANS_RELATIVE_DIR" not in adapter_text, (
        "the old repo-relative PLANS_RELATIVE_DIR name must not survive the global move"
    )




# ---------------------------------------------------------------------------
# phase.ts adapter (docs/pi-plan-mode.md) — source pins for the arming/gate
# wiring; Task 4's submit_plan tool extends the same registerPhase function.
# ---------------------------------------------------------------------------

PHASE_TS = EXTENSIONS_DIR / "phase.ts"


def test_index_registers_phase_after_guards():
    """registerPhase must be called after registerGuards in index.ts, and the
    registration-order comment block above registerHandoff must mention the phase gate —
    emitToolCall (runner.js:701) runs tool_call handlers in registration order and
    short-circuits only on `block: true`, so a phase gate registered before the security
    guards would let plan-phase steering preempt a security verdict, and a future reorder
    of the call lines must not silently change which block reason wins."""
    text = PI_EXTENSIONS_INDEX.read_text(encoding="utf-8")
    guards_pos = text.find("registerGuards(pi, root);")
    phase_pos = text.find("registerPhase(pi, root);")
    assert guards_pos != -1, "index.ts must call registerGuards(pi, root)"
    assert phase_pos != -1, "index.ts must call registerPhase(pi, root)"
    assert phase_pos > guards_pos, (
        "registerPhase(pi, root) must be called after registerGuards(pi, root) — the phase "
        "gate observes calls the security guards already vetted, never the other way round"
    )
    handoff_pos = text.find("registerHandoff(pi, root);")
    assert handoff_pos != -1, "index.ts must call registerHandoff(pi, root)"
    lines_above = text[:handoff_pos].rstrip().splitlines()
    comment_block = []
    for line in reversed(lines_above):
        if line.strip().startswith("//"):
            comment_block.append(line)
        else:
            break
    assert any("phase gate" in line for line in comment_block), (
        "the registration-order comment block above registerHandoff(pi, root) must mention "
        "the phase gate — the comment is the pinned record of why handler order matters, so "
        "it must stay in sync with the registerPhase call"
    )


def _phase_handler_block(event_name: str) -> str:
    """phase.ts source from `pi.on("<event>")` to that registration's closing `});` — the
    two-space indentation anchor keeps a source pin scoped to one handler's body instead of
    the whole file, so a same-shaped guard elsewhere (e.g. submit_plan's own hasUI check)
    can never satisfy a pin meant for this handler."""
    text = PHASE_TS.read_text(encoding="utf-8")
    start = text.find(f'pi.on("{event_name}"')
    assert start != -1, f"phase.ts must register a {event_name} handler"
    return text[start : text.index("\n  });", start)]


def test_phase_gate_hasui_guard_present():
    """phase.ts's before_agent_start must early-return when there is no dialog-capable UI —
    plan phase never arms headless (a `-p`/print run must behave as if the feature did not
    exist), and ctx.ui.notify has no surface to warn on there. Scoped to the handler's own
    block: submit_plan (Task 4) adds its own !ctx.hasUI branch that throws instead of
    returning, and that must never satisfy this pin."""
    block = _phase_handler_block("before_agent_start")
    assert "if (!ctx.hasUI) return undefined;" in block, (
        "phase.ts's before_agent_start must carry the `if (!ctx.hasUI) return undefined;` "
        "early-return — arming a headless session would gate edit/write with no way to tell "
        "the user why"
    )


def test_submit_plan_hasui_throw_pinned():
    """submit_plan's execute must throw actionable guidance when !ctx.hasUI instead of
    rendering a dialog into the void: a headless run (print/json mode, or a dispatched child)
    can never reach a user, so the call must fail loudly with the pinned route out — the
    session is not left half-approved."""
    text = PHASE_TS.read_text(encoding="utf-8")
    start = text.find('name: "submit_plan"')
    assert start != -1, "phase.ts must register the submit_plan tool inside registerPhase"
    block = text[start:]
    assert "if (!ctx.hasUI)" in block, (
        "submit_plan's execute must guard on !ctx.hasUI before any dialog tier"
    )
    assert (
        "submit_plan needs an interactive session — run the phase-armed command in the TUI, "
        "or proceed without the plan gate." in block
    ), "the !ctx.hasUI branch must throw the pinned guidance text"


def test_submit_plan_own_flip_flag_pinned():
    """Approval's own setModel call fires a model_select event with source "set" — without
    the ourFlip guard in that handler, the approval flip would read as a user override and
    instantly disarm the execute phase it just armed. Regression pin on the guard (Task 3
    landed it; this keeps any model_select rewrite honest)."""
    block = _phase_handler_block("model_select")
    assert "ourFlip" in block, (
        "the model_select handler must consult ourFlip before disarming — approve-flip's own "
        "setModel must not self-disarm the phase it just transitioned"
    )


# ---------------------------------------------------------------------------
# Guard/hint event-translation contract. Golden-inventory ratchets over
# pi/extensions/*.ts — module-level literals asserted equal to what's on disk, per
# docs/ci-validation.md §1.
# ---------------------------------------------------------------------------

_EXTENSION_TS_FILES = sorted(EXTENSIONS_DIR.glob("*.ts"))
_NON_INDEX_TS_FILES = [p for p in _EXTENSION_TS_FILES if p.name != "index.ts"]

_IMPORT_FROM_RE = re.compile(
    # [^}]* (not a DOTALL .*?) so this cannot swallow past the FIRST closing brace it meets —
    # a lazy .*? still crosses unrelated statements in between when the file has multiple
    # `import ... from "..."` blocks in one file. The `\*\s+as\s+\S+` alternative is required
    # separately from `\S+` — for `import * as Type from "typebox"`, `\S+` greedily consumes
    # only `*` (stops at the following space), and then `\s+from` fails to match "as Type
    # from...", so the WHOLE alternation fails at that position with no backtrack into a
    # shorter match; without this explicit alternative a namespace import silently never
    # matches at all, rather than merely mis-capturing.
    r'import\s+(type\s+)?(?:\{[^}]*\}|\*\s+as\s+\S+|\S+)\s+from\s+["\']([^"\']+)["\']',
)

# Bare side-effect imports (`import "polyfill"`) have no `from` clause at all, so they never
# match _IMPORT_FROM_RE regardless of alternation — a structurally separate pattern, not a gap
# in the one above.
_IMPORT_SIDE_EFFECT_RE = re.compile(r'import\s+(type\s+)?["\']([^"\']+)["\']')


def test_no_extension_file_has_a_value_import_of_a_bare_specifier():
    """Every @earendil-works/pi-coding-agent import here is `import type` (this adapter narrows
    tool events with a manual `toolName === "..."` check plus a cast, never the SDK's
    `isToolCallEventType` runtime helper) — but the real rationale is broader than that one
    package: tests/test_pi_extension.py and test_pi_contract.py drive these files under
    `node --experimental-strip-types`, which has no bundler, no jiti, and no node_modules alias
    resolution beyond plain Node module resolution. A value import of ANY bare specifier (a
    package name, not `node:*` or a relative `./*.ts` path) breaks that harness the same way a
    value import of the SDK would — e.g. `import { Type } from "typebox"` would sail through the
    old package-name-hardcoded check while still breaking every pytest run. Zero violations
    today; this is a pure strengthening, not a behavior change."""
    violations = []
    for path in _EXTENSION_TS_FILES:
        text = path.read_text(encoding="utf-8")
        for pattern in (_IMPORT_FROM_RE, _IMPORT_SIDE_EFFECT_RE):
            for match in pattern.finditer(text):
                is_type_only, specifier = match.group(1), match.group(2)
                if is_type_only is not None:
                    continue
                if specifier.startswith("node:") or specifier.startswith("./") or specifier.startswith("../"):
                    continue
                violations.append(f"{path.relative_to(ROOT)}: {match.group(0)!r}")
    assert not violations, (
        "pi/extensions/*.ts must not value-import any bare specifier (only `node:*` or a "
        f"relative `./*.ts` import may be a value import) — found:\n" + "\n".join(violations)
    )


def test_node_child_process_imported_in_exactly_guard_runner():
    importers = []
    for path in _EXTENSION_TS_FILES:
        text = path.read_text(encoding="utf-8")
        if re.search(r'from\s+["\']node:child_process["\']', text) or "require(\"node:child_process\")" in text:
            importers.append(path.name)
    assert importers == ["guard-runner.ts"], (
        "node:child_process must be imported in exactly guard-runner.ts — the sole auditable "
        f"process-spawn boundary for the adapter; found it imported in: {importers}"
    )


def test_no_shell_true_under_extensions():
    violations = [
        str(p.relative_to(ROOT)) for p in _EXTENSION_TS_FILES if re.search(r"shell\s*:\s*true", p.read_text(encoding="utf-8"))
    ]
    assert not violations, f"shell: true is forbidden under pi/extensions/ — found in: {violations}"


def test_dispatch_profile_is_sdk_free():
    """Profile resolution is pure domain policy, not a Pi/process adapter."""
    text = DISPATCH_PROFILE_TS.read_text(encoding="utf-8")
    assert "pi-coding-agent" not in text
    assert "node:child_process" not in text


def test_extension_ts_files_excluding_index_stay_under_line_cap():
    """A volume bound, not a semantic guard-logic detector — no regex reliably distinguishes
    genuine guard logic from an unusually long comment or type block, and one that tried would
    either miss unusual patterns or false-positive on prose. Bounded line count plus the
    child_process/shell:true ratchets above give real containment without pretending to detect
    reimplemented guard logic directly."""
    LINE_CAP = 250
    violations = []
    for path in _NON_INDEX_TS_FILES:
        n = len(path.read_text(encoding="utf-8").splitlines())
        if n > LINE_CAP:
            violations.append(f"{path.name}: {n} lines")
    assert not violations, f"pi/extensions/*.ts files (excluding index.ts) must stay <= {LINE_CAP} lines: {violations}"


_DUMP_MEMORY_GUIDANCE_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
console.log(JSON.stringify({
  entryTypes: mod.ENTRY_TYPES,
  toolName: mod.MEMORY_TOOL_NAME,
  section: mod.memoryGuidanceSection(),
}));
"""


def _load_memory_runtime_module():
    """Loads bin/swe-workbench-memory the same way tests/test_memory_script.py does — a
    separate load (test files don't import across each other), but reading, never mirroring,
    the runtime's own ENTRY_TYPES value."""
    import importlib.machinery
    import importlib.util
    import sys

    runtime_path = ROOT / "bin" / "swe-workbench-memory"
    loader = importlib.machinery.SourceFileLoader(
        "swe_workbench_memory_runtime_pi_contract", str(runtime_path)
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


@pytest.mark.skipif(
    shutil.which("node") is None,
    reason="requires Node (memory-guidance.ts dump)",
)
def test_memory_guidance_entry_types_matches_runtime_exactly():
    """Parity pin — memory-guidance.ts's ENTRY_TYPES must equal bin/swe-workbench-memory's
    ENTRY_TYPES exactly (order included), so the tool's schema/guidance can never silently
    drift from what the runtime actually accepts."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "dump-memory-guidance.mjs"
        driver.write_text(_DUMP_MEMORY_GUIDANCE_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(EXTENSIONS_DIR / "memory-guidance.ts")],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)

    runtime = _load_memory_runtime_module()
    assert tuple(dumped["entryTypes"]) == tuple(runtime.ENTRY_TYPES)
    assert dumped["toolName"] == "memory_record"
    assert dumped["section"]["title"]
    assert dumped["section"]["body"]


def test_memory_guidance_ts_imports_nothing_but_is_pure_text():
    """memory-guidance.ts must import NOTHING from the Pi SDK, not even as a type — same
    domain-layer discipline as tool-vocab.ts (this file's own header states the rule; this
    test enforces it). The generic bare-specifier scan above also covers this file once it
    exists, but this test pins the STRONGER "zero imports at all" bar this specific file's
    header commits to, which the generic scan does not (it would accept `import type`)."""
    text = (EXTENSIONS_DIR / "memory-guidance.ts").read_text(encoding="utf-8")
    import_lines = [
        line for line in text.splitlines() if re.match(r"^\s*import\b", line)
    ]
    assert import_lines == [], f"memory-guidance.ts must have zero imports: {import_lines}"


def _node_major_version():
    node = shutil.which("node")
    if node is None:
        return None
    result = subprocess.run([node, "--version"], capture_output=True, text=True, env=_CLEAN_ENV, timeout=10)
    return int(result.stdout.strip().lstrip("v").split(".")[0])


_NODE_MAJOR = _node_major_version()
_NODE_TOO_OLD = _NODE_MAJOR is None or _NODE_MAJOR < 22

if _NODE_TOO_OLD and os.environ.get("CI"):
    pytest.fail(
        "Node >= 22 required for pi contract tests that dump GUARD_DISPATCH but not found (or "
        "too old) in CI — check the pytest job's actions/setup-node step",
        pytrace=False,
    )

requires_node = pytest.mark.skipif(
    _NODE_TOO_OLD, reason="requires Node >= 22 (--experimental-strip-types) to import cc-payload.ts"
)

_SUBMIT_PLAN_SCHEMA_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
let registered;
const stubPi = { on() {}, registerTool(tool) { registered = tool; } };
mod.registerPhase(stubPi, process.argv[3]);
if (registered === undefined) throw new Error("registerPhase registered no tool — is SWE_WORKBENCH_PI_TOOLS=0 leaking in?");
console.log(JSON.stringify({ name: registered.name, parameters: registered.parameters }));
"""


@requires_node
def test_submit_plan_schema_pinned():
    """submit_plan's parameters as data, via the same node-driver shape as the ask-user and
    task schema ratchets: a plain JSON-Schema object literal (ask-user.ts's module docstring
    records why TypeBox value imports are forbidden here), one required string property
    `plan`, and nothing else — the plan payload is the approval artifact, so a looser schema
    would let a call arrive without it."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "submit-plan-schema-dump.mjs"
        driver.write_text(_SUBMIT_PLAN_SCHEMA_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), tmp],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["name"] == "submit_plan"
    parameters = dumped["parameters"]
    assert isinstance(parameters, dict), "parameters must serialize as a plain JSON object"
    assert parameters.get("type") == "object"
    assert set(parameters.get("properties", {})) == {"plan"}, (
        "submit_plan takes exactly one property — the plan text"
    )
    assert parameters["properties"]["plan"].get("type") == "string"
    assert set(parameters.get("required", [])) == {"plan"}


_PHASE_TIER_DRIVER = """
import { pathToFileURL } from "node:url";
const [, , phasePolicyPath, modelPolicyPath] = process.argv;
const phasePolicy = await import(pathToFileURL(phasePolicyPath).href);
const modelPolicy = await import(pathToFileURL(modelPolicyPath).href);
const models = (row) => (typeof row.model === "string" ? [row.model] : row.model);
const dump = {};
for (const provider of modelPolicy.SUPPORTED_PROVIDERS) {
  dump[provider] = {
    plan: phasePolicy.resolvePhaseModels(provider, "plan"),
    execute: phasePolicy.resolvePhaseModels(provider, "execute"),
    opusModels: models(modelPolicy.MODEL_POLICY[provider].opus),
    sonnetModels: models(modelPolicy.MODEL_POLICY[provider].sonnet),
  };
}
dump["not-a-provider"] = {
  plan: phasePolicy.resolvePhaseModels("not-a-provider", "plan"),
  execute: phasePolicy.resolvePhaseModels("not-a-provider", "execute"),
};
console.log(JSON.stringify(dump));
"""


@requires_node
def test_phase_tier_resolution_identity():
    """Single-source-of-truth posture, same as test_default_tier_effort_reproduces_ticket_matrix:
    resolvePhaseModels' result is asserted identical — as a full, order-preserving list — to
    MODEL_POLICY's own opus (plan) and sonnet (execute) rows, never a second hand-copied id
    table, and undefined for unsupported providers. List equality also pins the result shape
    to model ids only: a thinking entry here would mean a phase flip silently changes session
    effort, which decision doc §4 defers."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-tier-dump.mjs"
        driver.write_text(_PHASE_TIER_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_POLICY_TS), str(MODEL_POLICY_TS)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    for provider, row in dumped.items():
        if provider == "not-a-provider":
            # JSON.stringify drops undefined values, so "returned undefined" round-trips
            # as an absent key — membership is the faithful assertion, not .get().
            assert "plan" not in row and "execute" not in row, (
                "resolvePhaseModels must return undefined for unsupported providers — the "
                "caller notifies and stays on the current model"
            )
            continue
        assert row["plan"] == row["opusModels"], (
            f"plan phase must resolve {provider!r}'s full opus model list in preference "
            f"order ({row['opusModels']!r}), got {row['plan']!r}"
        )
        assert row["execute"] == row["sonnetModels"], (
            f"execute phase must resolve {provider!r}'s full sonnet model list in "
            f"preference order ({row['sonnetModels']!r}), got {row['execute']!r}"
        )


_PHASE_BEHAVIOR_DRIVER = """
import { pathToFileURL } from "node:url";
const phasePolicy = await import(pathToFileURL(process.argv[2]).href);
const planMarker = "<!-- swb-phase: plan -->";
const dump = {
  evilSiblingBlocked: phasePolicy.isMutationBlocked("edit", "/x/plans-evil/f.md", "/x/plans", "plan"),
  plansDirItselfAllowed: phasePolicy.isMutationBlocked("edit", "/x/plans", "/x/plans", "plan"),
  executeNeverBlocks: phasePolicy.isMutationBlocked("edit", "/x/elsewhere/f.md", "/x/plans", "execute"),
  disarmedNeverBlocks: phasePolicy.isMutationBlocked("edit", "/x/elsewhere/f.md", "/x/plans", "disarmed"),
  otherToolNeverBlocks: phasePolicy.isMutationBlocked("bash", "/x/elsewhere/f.md", "/x/plans", "plan"),
  wholeLinePlanMarker: phasePolicy.extractPhase(`intro\\n${planMarker}\\noutro`),
  crlfWholeLinePlanMarker: phasePolicy.extractPhase(`intro\\r\\n${planMarker}\\r\\noutro`),
  inlinePlanMarkerIgnored: phasePolicy.extractPhase(`intro ${planMarker} outro`),
  disarmedSectionEmpty: phasePolicy.phaseSystemSection("disarmed"),
};
console.log(JSON.stringify(dump));
"""


@requires_node
def test_phase_policy_behavior():
    """The gate's edges as behavior, not source shape: a sibling directory whose name merely
    starts with the plans dir stays blocked (separator-suffixed prefix, not startsWith), the
    plans dir itself stays writable, execute/disarmed states and non-mutation tools never
    block, the plan marker counts only as a whole line (CRLF included, an inline occurrence
    ignored), and the disarmed state injects no system section."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-behavior-dump.mjs"
        driver.write_text(_PHASE_BEHAVIOR_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_POLICY_TS)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["evilSiblingBlocked"] is True
    assert dumped["plansDirItselfAllowed"] is False
    for key in ("executeNeverBlocks", "disarmedNeverBlocks", "otherToolNeverBlocks"):
        assert dumped[key] is False
    assert dumped["wholeLinePlanMarker"] == "plan"
    assert dumped["crlfWholeLinePlanMarker"] == "plan"
    # extractPhase returns undefined for the inline case — JSON.stringify drops it, so
    # the faithful assertion is key absence, not a null value.
    assert "inlinePlanMarkerIgnored" not in dumped
    assert dumped["disarmedSectionEmpty"] == ""


_PHASE_GATE_GLOBAL_DIR_DRIVER = """
import { homedir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const stubPi = { on(name, fn) { handlers[name] = fn; }, registerTool() {} };
mod.registerPhase(stubPi, process.argv[3]);
// Arm plan phase; no current model, so the arming flip degrades to a notify the stub ui eats.
await handlers.before_agent_start(
  { prompt: "intro\\n<!-- swb-phase: plan -->\\noutro", systemPrompt: "" },
  { hasUI: true, ui: { notify() {} }, model: undefined },
);
const blocked = (cwd, path) => {
  const r = handlers.tool_call({ toolName: "edit", input: { path } }, { cwd });
  return r !== undefined && r.block === true;
};
// The same homedir base the handler resolves (the env strips PI_CODING_AGENT_DIR so a
// future switch to the SDK's getAgentDir stays deterministic): every global-plans path is
// built relative to it, nothing is written.
const globalPlans = join(homedir(), ".pi", "agent", "plans");
const dump = {
  globalPlansFromRepoA: blocked(process.argv[4], join(globalPlans, "f.md")),
  globalPlansFromRepoB: blocked(process.argv[5], join(globalPlans, "f.md")),
  globalPlansDirItself: blocked(process.argv[4], globalPlans),
  repoLocalPlansUnderRepoA: blocked(process.argv[4], join(process.argv[4], "docs/superpowers/plans/f.md")),
  pluginRootPlansFromRepoA: blocked(process.argv[4], join(process.argv[3], "docs/superpowers/plans/f.md")),
  elsewhereUnderHome: blocked(process.argv[4], join(homedir(), "elsewhere", "f.md")),
  outsideRepoA: blocked(process.argv[4], join(process.argv[4], "src/main.ts")),
};
console.log(JSON.stringify(dump));
"""


@requires_node
def test_phase_gate_allowlist_anchored_to_global_plans_dir():
    """The gate's allowlist must anchor to the user-global plans dir under Pi's agent dir —
    never to the session cwd or the plugin install root: ~/.pi/agent/plans writes stay
    writable from ANY working repo (Claude Code parity — one canonical plans dir that
    survives worktree switches), while the repo-local docs/superpowers/plans path the v1
    gate allowed is now blocked — a re-anchoring regression to resolve(cwd, ...) fails
    here. Driven behaviorally through the real tool_call handler with a plugin root and
    two distinct working cwds; paths are only computed against the handler's resolved
    base, so the real ~/.pi/agent/plans is never written."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-gate-global-dump.mjs"
        driver.write_text(_PHASE_GATE_GLOBAL_DIR_DRIVER, encoding="utf-8")
        plugin_root = str(Path(tmp) / "plugin-root")
        repo_a = str(Path(tmp) / "repo-a")
        repo_b = str(Path(tmp) / "repo-b")
        env = {k: v for k, v in _CLEAN_ENV.items() if k != "PI_CODING_AGENT_DIR"}
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), plugin_root, repo_a, repo_b],
            capture_output=True, text=True, env=env, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    for key in ("globalPlansFromRepoA", "globalPlansFromRepoB", "globalPlansDirItself"):
        assert dumped[key] is False, (
            f"{key}: a ~/.pi/agent/plans write must never be blocked — the allowlist anchors "
            "to the user-global plans dir, not the session cwd or plugin root"
        )
    for key in ("repoLocalPlansUnderRepoA", "pluginRootPlansFromRepoA", "elsewhereUnderHome", "outsideRepoA"):
        assert dumped[key] is True, (
            f"{key}: only the global plans dir is writable in plan phase — repo-local or "
            "plugin-root plans paths and every other target must stay blocked"
        )


_PHASE_TRANSITION_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const tools = {};
const stubPi = {
  on(name, fn) { handlers[name] = fn; },
  registerTool(def) { tools[def.name] = def; },
};
mod.registerPhase(stubPi, process.argv[3]);
let flipWarnings = 0;
const ctx = {
  hasUI: true,
  mode: "non-tui",
  // Count only the flip-degradation warns (each ends "…current model.") — the approval
  // path now also notifies (execution-starting), which is not a flip attempt.
  ui: { notify(msg) { if (/current model\\.$/.test(msg)) flipWarnings += 1; }, confirm: async () => true },
  model: undefined,
};
const start = (prompt) => handlers.before_agent_start({ prompt, systemPrompt: "" }, ctx);
const editBlocked = () => {
  const r = handlers.tool_call(
    { toolName: "edit", input: { path: "src/main.ts" } },
    { cwd: "/repo" },
  );
  return r !== undefined && r.block === true;
};
const disarmedDoesNotBlock = editBlocked();
await start("go\\n<!-- swb-phase: plan -->\\nnow");
const planArmsAndBlocks = editBlocked();
// Non-tui mode routes approval through ctx.ui.confirm, stubbed to Approve.
await tools.submit_plan.execute("t1", { plan: "the plan" }, undefined, () => {}, ctx);
const approvalReleasesGate = !editBlocked();
await start("go\\n<!-- swb-phase: plan -->\\nagain");
const planAfterApprovalReArms = editBlocked();
await start("plain follow-up question");
const plainFollowUpStillBlocks = editBlocked();
console.log(JSON.stringify({
  disarmedDoesNotBlock,
  planArmsAndBlocks,
  approvalReleasesGate,
  planAfterApprovalReArms,
  plainFollowUpStillBlocks,
  flipWarnings,
}));
"""


@requires_node
def test_plan_marker_arms_from_any_state():
    """A plan-marker invocation arms plan phase from ANY state and the latest explicit plan
    command wins: the marker arms from disarmed, submit_plan approval releases the gate, and
    a later plan command re-arms it (v1 required disarmed, so a plan command after approval
    was ignored — the closed re-entry gap). Every arming/approval turn attempts its model
    flip exactly once — the driver's undefined model makes each degrade to a warning, so one
    warning per turn is that attempt — and a plain follow-up never re-triggers anything."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-transition-dump.mjs"
        driver.write_text(_PHASE_TRANSITION_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), str(tmp)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["disarmedDoesNotBlock"] is False
    assert dumped["planArmsAndBlocks"] is True, (
        "a plan marker must arm the plan gate from disarmed"
    )
    assert dumped["approvalReleasesGate"] is True, (
        "submit_plan approval must release the plan gate — execution never blocks"
    )
    assert dumped["planAfterApprovalReArms"] is True, (
        "a plan marker after approval must re-arm plan phase — latest explicit plan "
        "command wins"
    )
    assert dumped["plainFollowUpStillBlocks"] is True, (
        "a plain follow-up must neither transition nor disarm — detection is "
        "invocation-turn only"
    )
    assert dumped["flipWarnings"] == 3, (
        "each of the three arming/approval turns must attempt its model flip exactly "
        "once, and the plain turn none"
    )


_PHASE_CUSTOM_RUN_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const stubPi = { on(name, fn) { handlers[name] = fn; }, registerTool() {} };
mod.registerPhase(stubPi, process.argv[3]);
const ctx = { hasUI: true, mode: "non-tui", ui: { notify() {}, confirm: async () => true }, model: undefined };
const blocked = () => {
  const r = handlers.tool_call({ toolName: "edit", input: { path: "src/main.ts" } }, { cwd: "/repo" });
  return r !== undefined && r.block === true;
};
// A pi.sendMessage(..., { triggerTurn: true }) run: messageType "custom", no `prompt` field.
const custom = () => handlers.before_agent_start({ messageType: "custom", message: {}, systemPrompt: "" }, ctx);
const disarmedCustom = await custom();
const disarmedCustomArms = blocked();
const armed = await handlers.before_agent_start(
  { messageType: "user", prompt: "go\\n<!-- swb-phase: plan -->\\nnow", systemPrompt: "" }, ctx);
const armedCustom = await custom();
console.log(JSON.stringify({
  disarmedCustom: disarmedCustom ?? null,
  disarmedCustomArms,
  armedSystemPrompt: armed?.systemPrompt ?? null,
  armedCustomSystemPrompt: armedCustom?.systemPrompt ?? null,
}));
"""


@requires_node
def test_custom_message_run_keeps_phase_section_and_never_arms():
    """Pi 1.3.0 fires before_agent_start for `sendMessage(..., { triggerTurn: true })` runs with
    messageType "custom" and no `prompt`. Such a run must not arm plan phase (there is no
    command text to carry a marker), but an already-armed phase must still govern it — an
    exception from reading the missing prompt is swallowed by the handler's catch, which
    would silently drop the phase section from the system prompt."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-custom-run-dump.mjs"
        driver.write_text(_PHASE_CUSTOM_RUN_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), str(tmp)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["disarmedCustom"] is None, (
        "a custom-message run from the disarmed state must leave the system prompt untouched"
    )
    assert dumped["disarmedCustomArms"] is False, (
        "a custom-message run carries no command text and must never arm plan phase"
    )
    assert dumped["armedSystemPrompt"], "the user plan turn must append the plan section"
    assert dumped["armedCustomSystemPrompt"] == dumped["armedSystemPrompt"], (
        "an armed plan phase must still append its section on a custom-message run — "
        "a swallowed prompt-read error would drop it"
    )


_PHASE_KICKOFF_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const tools = {};
const sent = [];
const notifies = [];
const stubPi = {
  on(name, fn) { handlers[name] = fn; },
  registerTool(def) { tools[def.name] = def; },
  sendUserMessage(text) { sent.push(text); },
};
mod.registerPhase(stubPi, process.argv[3]);
// model: undefined -> both flips degrade to warns; the kickoff must still fire (degraded start).
const ctx = {
  hasUI: true,
  mode: "non-tui",
  ui: { notify(msg) { notifies.push(msg); }, confirm: async () => true },
  model: undefined,
};
const start = (p) => handlers.before_agent_start({ prompt: p, systemPrompt: "" }, ctx);
start("x\\n<!-- swb-phase: plan -->\\ny");
await tools.submit_plan.execute("t1", { plan: "p" }, undefined, () => {}, ctx);
const deferredUntilSettle = sent.length;
const notifyOnApproval = notifies.some((m) => /execution starting automatically/i.test(m));
await handlers.agent_settled?.(undefined, ctx);
const kickoffCount = sent.length;
const kickoffText = sent[0] ?? "";
const section = await start("continue");
const execSectionGoverns = (section?.systemPrompt ?? "").includes("Execute phase");
await handlers.agent_settled?.(undefined, ctx);
const exactlyOnceAfterDischarge = sent.length;
handlers.session_before_switch(undefined, ctx);
await handlers.agent_settled?.(undefined, ctx);
const switchResetsPending = sent.length;
console.log(JSON.stringify({
  deferredUntilSettle, notifyOnApproval, kickoffCount, kickoffText,
  execSectionGoverns, exactlyOnceAfterDischarge, switchResetsPending,
}));
"""


@requires_node
def test_submit_plan_approval_kicks_off_execution_once():
    """Approve a plan and execution starts exactly once via a settled follow-up turn."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-kickoff-dump.mjs"
        driver.write_text(_PHASE_KICKOFF_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), str(tmp)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["deferredUntilSettle"] == 0, (
        "the kickoff must defer until the approval run settles — firing inside the "
        "tool call would land the turn under the stale plan-governed prompt"
    )
    assert dumped["notifyOnApproval"] is True, (
        "approval must notify the user that execution is starting automatically"
    )
    assert dumped["kickoffCount"] == 1, (
        "plan approval must start execution exactly once via sendUserMessage"
    )
    assert dumped["kickoffText"].startswith("Plan approved by the user"), (
        "the kickoff must address the model as an execution instruction"
    )
    assert dumped["execSectionGoverns"] is True, (
        "the post-approval turn must be governed by the execute-phase section"
    )
    assert dumped["exactlyOnceAfterDischarge"] == 1, (
        "an execute-governed turn must discharge the pending kickoff — no duplicate send"
    )
    assert dumped["switchResetsPending"] == 1, (
        "a session switch must reset the pending kickoff — no stale send in the "
        "switched-to session"
    )


_PHASE_KICKOFF_RETRY_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const tools = {};
const sent = [];
let sendAttempts = 0;
const stubPi = {
  on(name, fn) { handlers[name] = fn; },
  registerTool(def) { tools[def.name] = def; },
  // Throws exactly once: models the swallowed-send failure (SDK extension wrapper),
  // then succeeds — the pending flag must survive the failure and retry on next settle.
  sendUserMessage(text) {
    sendAttempts += 1;
    if (sendAttempts === 1) throw new Error("simulated send failure");
    sent.push(text);
  },
};
mod.registerPhase(stubPi, process.argv[3]);
const ctx = {
  hasUI: true,
  mode: "non-tui",
  ui: { notify() {}, confirm: async () => true },
  model: undefined,
};
const start = (p) => handlers.before_agent_start({ prompt: p, systemPrompt: "" }, ctx);
start("x\\n<!-- swb-phase: plan -->\\ny");
await tools.submit_plan.execute("t1", { plan: "p" }, undefined, () => {}, ctx);
// First settle: the send throws — the handler's catch must contain it (an escaping
// throw rejects this await) and the flag must survive the swallowed failure.
let handlerSurvivedThrow = false;
try {
  await handlers.agent_settled?.(undefined, ctx);
  handlerSurvivedThrow = true;
} catch {
  handlerSurvivedThrow = false;
}
const nothingSentAfterFailure = sent.length;
// Second settle: the retry succeeds only if the flag was never cleared in the handler.
await handlers.agent_settled?.(undefined, ctx);
const retriedOnNextSettle = sent.length;
// An execute-governed turn discharges the flag; further settles never re-send.
await start("continue");
await handlers.agent_settled?.(undefined, ctx);
const staysExactlyOnceAfterDischarge = sent.length;
console.log(JSON.stringify({
  handlerSurvivedThrow, nothingSentAfterFailure, retriedOnNextSettle,
  staysExactlyOnceAfterDischarge,
}));
"""


@requires_node
def test_kickoff_send_failure_is_swallowed_and_retried():
    """A failed kickoff send is swallowed, retried next settle, discharged exactly once."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-kickoff-retry-dump.mjs"
        driver.write_text(_PHASE_KICKOFF_RETRY_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), str(tmp)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["handlerSurvivedThrow"] is True, (
        "the handler's catch must contain a throwing send — an escaping throw reaches "
        "the extension runner uncaught"
    )
    assert dumped["nothingSentAfterFailure"] == 0, (
        "a failed send must record nothing"
    )
    assert dumped["retriedOnNextSettle"] == 1, (
        "the pending flag must survive a swallowed send — the kickoff retries on the "
        "next settle rather than being lost"
    )
    assert dumped["staysExactlyOnceAfterDischarge"] == 1, (
        "after an execute-governed discharge, no further settle may re-send"
    )


_PHASE_DUPLICATE_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const tools = {};
const sent = [];
const confirms = [];
const stubPi = {
  on(name, fn) { handlers[name] = fn; },
  registerTool(def) { tools[def.name] = def; },
  sendUserMessage(text) { sent.push(text); },
};
mod.registerPhase(stubPi, process.argv[3]);
const ctx = {
  hasUI: true,
  mode: "non-tui",
  ui: {
    notify() {},
    confirm: async () => { confirms.push(1); return true; },
  },
  model: undefined,
};
const start = (p) => handlers.before_agent_start({ prompt: p, systemPrompt: "" }, ctx);
start("x\\n<!-- swb-phase: plan -->\\ny");
await tools.submit_plan.execute("t1", { plan: "p" }, undefined, () => {}, ctx);
await handlers.agent_settled?.(undefined, ctx);
await start("continue");
const dup = await tools.submit_plan.execute("t2", { plan: "p2" }, undefined, () => {}, ctx);
const confirmsAfterDuplicate = confirms.length;
const sentAfterDuplicate = sent.length;
const dupText = dup?.content?.[0]?.text ?? "";
handlers.model_select({ source: "set" });
await tools.submit_plan.execute("t3", { plan: "p3" }, undefined, () => {}, ctx);
const confirmsAfterDisarmed = confirms.length;
await handlers.agent_settled?.(undefined, ctx);
const sentAfterDisarmed = sent.length;
console.log(JSON.stringify({
  confirmsAfterDuplicate, sentAfterDuplicate, dupText,
  confirmsAfterDisarmed, sentAfterDisarmed,
}));
"""


@requires_node
def test_submit_plan_duplicate_approval_is_idempotent():
    """A second submit_plan while in execute is a no-op; disarmed keeps the full flow."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-duplicate-dump.mjs"
        driver.write_text(_PHASE_DUPLICATE_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), str(tmp)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["confirmsAfterDuplicate"] == 1, (
        "a duplicate submit_plan while in execute must return before the approval dialog"
    )
    assert dumped["sentAfterDuplicate"] == 1, (
        "a duplicate approval must not launch a second execution kickoff"
    )
    assert "already approved" in dumped["dupText"], (
        "the duplicate guard must return idempotent guidance text"
    )
    assert dumped["confirmsAfterDisarmed"] == 2, (
        "a disarmed (resume-mid-plan) submit_plan must keep the full approval flow"
    )
    assert dumped["sentAfterDisarmed"] == 2, (
        "an approval from disarmed must still kick off execution"
    )


_PHASE_KICKOFF_CANCEL_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const tools = {};
const sent = [];
const stubPi = {
  on(name, fn) { handlers[name] = fn; },
  registerTool(def) { tools[def.name] = def; },
  sendUserMessage(text) { sent.push(text); },
};
mod.registerPhase(stubPi, process.argv[3]);
const ctx = {
  hasUI: true,
  mode: "non-tui",
  ui: { notify() {}, confirm: async () => true },
  model: undefined,
};
const start = (p) => handlers.before_agent_start({ prompt: p, systemPrompt: "" }, ctx);
const planPrompt = "x\\n<!-- swb-phase: plan -->\\ny";
// A user override abandons the phase mid-wrap-up: the armed kickoff must cancel, else
// every settle re-sends it and each send starts a turn — a loop no user turn can break.
start(planPrompt);
await tools.submit_plan.execute("t1", { plan: "p" }, undefined, () => {}, ctx);
handlers.model_select({ source: "set" });
await handlers.agent_settled?.(undefined, ctx);
const overrideCancelsKickoff = sent.length;
await handlers.agent_settled?.(undefined, ctx);
const noLoopAfterOverride = sent.length;
// Re-arming plan while a kickoff is pending must cancel it: the user chose more planning.
start(planPrompt);
await tools.submit_plan.execute("t2", { plan: "p2" }, undefined, () => {}, ctx);
start(planPrompt);
await handlers.agent_settled?.(undefined, ctx);
const rearmCancelsKickoff = sent.length;
await handlers.agent_settled?.(undefined, ctx);
const noLoopAfterRearm = sent.length;
console.log(JSON.stringify({
  overrideCancelsKickoff, noLoopAfterOverride, rearmCancelsKickoff, noLoopAfterRearm,
}));
"""


@requires_node
def test_kickoff_pending_cancels_when_phase_leaves_execute():
    """A pending kickoff cancels when a user override or plan re-arm leaves execute."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-kickoff-cancel-dump.mjs"
        driver.write_text(_PHASE_KICKOFF_CANCEL_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), str(tmp)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["overrideCancelsKickoff"] == 0, (
        "a user model override abandons the phase — its pending kickoff must cancel"
    )
    assert dumped["noLoopAfterOverride"] == 0, (
        "a stranded kickoff flag re-sends on every settle — unbounded turn loop"
    )
    assert dumped["rearmCancelsKickoff"] == 0, (
        "re-arming plan phase must void the pending kickoff — the user chose more planning"
    )
    assert dumped["noLoopAfterRearm"] == 0, (
        "a stranded kickoff flag re-sends on every settle — unbounded turn loop"
    )


_PHASE_FLIP_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
const handlers = {};
const tools = {};
const flips = [];
const stubPi = {
  on(name, fn) { handlers[name] = fn; },
  registerTool(def) { tools[def.name] = def; },
  async setModel(m) { flips.push(m.provider + "/" + m.id); return true; },
};
mod.registerPhase(stubPi, process.argv[3]);
// google is the multi-id provider: both tier rows are ordered fallback lists, and find()
// deliberately misses each row's preferred id so the adapter must walk to the fallback.
const registry = {
  find(provider, id) {
    if (id === "gemini-4-argon" || id === "gemini-3.8-flash") return undefined;
    return { provider, id };
  },
};
const ctx = {
  hasUI: true,
  mode: "non-tui",
  ui: { notify() {}, confirm: async () => true },
  model: { provider: "google", id: "gemini-3.8-flash" },
  modelRegistry: registry,
};
const start = (p) => handlers.before_agent_start({ prompt: p, systemPrompt: "" }, ctx);
const editBlocked = () => {
  const r = handlers.tool_call(
    { toolName: "edit", input: { path: "src/main.ts" } },
    { cwd: "/repo" },
  );
  return r !== undefined && r.block === true;
};
start("x\\n<!-- swb-phase: plan -->\\ny");
const armFlipsToPlanFallback = flips[flips.length - 1];
const armed = editBlocked();
handlers.model_select({ source: "restore" });
const restorePreservesArming = editBlocked();
handlers.model_select({ source: "set" });
const setDisarms = !editBlocked();
start("x\\n<!-- swb-phase: plan -->\\ny");
await tools.submit_plan.execute("t1", { plan: "p" }, undefined, () => {}, ctx);
const approvalFlipsToExecuteFallback = flips[flips.length - 1];
const executeReleasesGate = !editBlocked();
console.log(JSON.stringify({
  armFlipsToPlanFallback, armed, restorePreservesArming, setDisarms,
  approvalFlipsToExecuteFallback, executeReleasesGate, flips,
}));
"""


@requires_node
def test_phase_flip_and_model_select_runtime():
    """Drive the real flip path end-to-end (ctx.model + modelRegistry.find + pi.setModel
    stubbed so candidates actually resolve) and pin the model_select disarm/preserve
    invariant at runtime: arming flips to the tier row's FALLBACK id (preferred id missed),
    "restore" preserves the armed gate, "set" disarms it, and approval flips to the
    execute tier's fallback — a regression in candidate order, an inverted source check,
    or a dropped flip attempt all fail here."""
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "phase-flip-dump.mjs"
        driver.write_text(_PHASE_FLIP_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(PHASE_TS), str(tmp)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["armFlipsToPlanFallback"] == "google/gemini-3.1-pro-preview", (
        "arming must walk the opus row's candidate order to the fallback id, not stop "
        "at the preferred id find() missed"
    )
    assert dumped["armed"] is True
    assert dumped["restorePreservesArming"] is True, (
        'model_select source "restore" (session resume) must not disarm the gate'
    )
    assert dumped["setDisarms"] is True, (
        'model_select source "set" (user override) must disarm the gate'
    )
    assert dumped["approvalFlipsToExecuteFallback"] == "google/gemini-3.7-flash", (
        "approval must walk the sonnet row's candidate order to its fallback id"
    )
    assert dumped["executeReleasesGate"] is True
    assert dumped["flips"] == [
        "google/gemini-3.1-pro-preview",
        "google/gemini-3.1-pro-preview",
        "google/gemini-3.7-flash",
    ], "exactly one flip per arming/approval turn, none for model_select events"


def test_containment_uses_path_sep():
    """isMutationBlocked's containment must use path.sep, not a hardcoded forward slash —
    on Windows join()/resolve() emit backslash paths, so a "/" prefix test would
    over-block the very plans dir the gate exists to keep writable."""
    src = PHASE_POLICY_TS.read_text(encoding="utf-8")
    assert 'import { sep } from "node:path"' in src
    assert "plansDir + sep" in src
    assert 'plansDir + "/"' not in src


_DUMP_DISPATCH_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);

function flatten(obj, prefix) {
  const out = [];
  for (const [k, v] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${k}` : k;
    if (v !== null && typeof v === "object" && !Array.isArray(v)) out.push(...flatten(v, path));
    else out.push(path);
  }
  return out;
}

const bashEvent = { input: { command: "x" } };
const writeEvent = { input: { content: "x", path: "y" } };
const editEvent = { input: { path: "y", edits: [{ oldText: "a", newText: "b" }] } };

const fields = {
  "bash_guard.sh": flatten(mod.bashPayload(bashEvent, "cwd-value")),
  "secret_guard.py": [
    ...flatten(mod.writePayload(writeEvent)),
    ...flatten(mod.editPayloads(editEvent)[0]),
  ],
  "workflow_resume_hint.sh": flatten(mod.resumeHintPayload("cwd-value", "startup")),
  "memory_hint.sh": flatten(mod.memoryHintPayload("cwd-value", "pi")),
  "skill_autoload_hint.sh": flatten(mod.skillHintPayload("path-value", "session-value")),
};

const bashPayload = mod.bashPayload(bashEvent, "cwd-value");

console.log(JSON.stringify({ dispatch: mod.GUARD_DISPATCH, fields, bashPayload }));
"""


@pytest.fixture(scope="module")
def cc_payload_dump():
    if _NODE_TOO_OLD:
        pytest.skip("requires Node >= 22")
    import tempfile

    node = shutil.which("node")
    assert node is not None
    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "dump.mjs"
        driver.write_text(_DUMP_DISPATCH_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(EXTENSIONS_DIR / "cc-payload.ts")],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def guard_dispatch(cc_payload_dump):
    return cc_payload_dump["dispatch"]


@requires_node
def test_guard_dispatch_script_paths_exist_and_are_executable(guard_dispatch):
    for tool, spec in guard_dispatch.items():
        script_path = ROOT / spec["scriptRelPath"]
        assert script_path.exists(), f"{tool}: {spec['scriptRelPath']} does not exist"
        # os.access(X_OK), never an exact-mode check — a umask-002 checkout legitimately
        # produces 0775 for an executable file, which an exact `& 0o111` comparison would flag.
        assert os.access(script_path, os.X_OK), f"{tool}: {spec['scriptRelPath']} is not executable"


@requires_node
def test_guard_dispatch_tool_name_casing_is_pinned(guard_dispatch):
    """secret_guard.py matches tool_name by exact string equality against "Write"/"Edit" — a
    lowercase leak here would silently no-op the guard while every other test stays green."""
    assert guard_dispatch["bash"]["ccToolName"] is None
    assert guard_dispatch["write"]["ccToolName"] == "Write"
    assert guard_dispatch["edit"]["ccToolName"] == "Edit"


@requires_node
def test_guard_dispatch_fail_postures_are_pinned(guard_dispatch):
    assert guard_dispatch["bash"]["failPosture"] == "closed"
    assert guard_dispatch["write"]["failPosture"] == "open"
    assert guard_dispatch["edit"]["failPosture"] == "open"


# Every JSON field path each hook actually reads, verified against hooks/*.sh|py source below.
REFERENCED_FIELDS = {
    "bash_guard.sh": {"cwd", "tool_input.command"},
    "secret_guard.py": {"tool_name", "tool_input.content", "tool_input.file_path", "tool_input.new_string"},
    "workflow_resume_hint.sh": {"cwd", "source"},
    "memory_hint.sh": {"cwd", "harness"},
    "skill_autoload_hint.sh": {"tool_input.file_path", "session_id"},
}


@requires_node
def test_referenced_fields_are_a_subset_of_adapter_payload_fields(cc_payload_dump):
    for hook, referenced in REFERENCED_FIELDS.items():
        carried = set(cc_payload_dump["fields"][hook])
        assert referenced <= carried, (
            f"{hook} reads field(s) {referenced - carried} that the adapter's payload for it "
            "never carries — that field would silently always read empty on Pi"
        )


@requires_node
def test_bash_payload_carries_the_session_cwd(cc_payload_dump):
    """bash_guard.sh judges git commands against the payload's cwd, so the adapter must pass the
    session cwd through verbatim rather than leave the hook on its spawn directory."""
    assert cc_payload_dump["bashPayload"] == {"cwd": "cwd-value", "tool_input": {"command": "x"}}


def test_referenced_fields_actually_appear_in_hook_source():
    """Sanity-checks REFERENCED_FIELDS against the real script text so a hook edit that renames
    or drops a field trips this ratchet, instead of the literal silently going stale."""
    sources = {
        "bash_guard.sh": (HOOKS_DIR / "bash_guard.sh").read_text(encoding="utf-8"),
        "secret_guard.py": (HOOKS_DIR / "secret_guard.py").read_text(encoding="utf-8"),
        "workflow_resume_hint.sh": (HOOKS_DIR / "workflow_resume_hint.sh").read_text(encoding="utf-8"),
        "memory_hint.sh": (HOOKS_DIR / "memory_hint.sh").read_text(encoding="utf-8"),
        "skill_autoload_hint.sh": (HOOKS_DIR / "skill_autoload_hint.sh").read_text(encoding="utf-8"),
    }
    for hook, fields in REFERENCED_FIELDS.items():
        text = sources[hook]
        for field in fields:
            leaf = field.rsplit(".", 1)[-1]
            assert leaf in text, f"{hook}: expected field leaf {leaf!r} (from {field!r}) not found in source"


# hooks/*.sh|py -> Pi wiring status. "wired": translated by guards.ts this phase. "n/a": the
# concept the hook manipulates either does not exist on Pi (documented in
# docs/pi-port.md §1) or is implemented natively by a Pi extension module
# instead of spawning the Claude hook script (documented in docs/cross-harness.md §1 for handoff_guard.py).
# "deferred": not wired, but the missing Pi capability is expected to arrive and unblock wiring
# — currently no rows sit in this bucket.
HOOK_PI_STATUS = {
    "bash_guard.sh": "wired",
    "secret_guard.py": "wired",
    "handoff_guard.py": "n/a",
    "context_mode_permission.py": "n/a",
    "workflow_resume_hint.sh": "wired",
    "memory_hint.sh": "wired",
    "skill_autoload_hint.sh": "wired",
    "worktree_permission_grant.sh": "n/a",
    "rtk_worktree_guard.sh": "n/a",
    "skill_usage_record.sh": "n/a",
    "skill_usage_flush.sh": "n/a",
}


def test_every_hook_script_has_a_pi_status_row():
    on_disk = {p.name for p in HOOKS_DIR.glob("*.sh")} | {p.name for p in HOOKS_DIR.glob("*.py")}
    assert on_disk == set(HOOK_PI_STATUS), (
        "hooks/*.sh|py has drifted from the Pi-wiring inventory — "
        f"only on disk: {sorted(on_disk - set(HOOK_PI_STATUS))}, "
        f"only in HOOK_PI_STATUS: {sorted(set(HOOK_PI_STATUS) - on_disk)}"
    )


def test_worktree_permission_grant_is_explicitly_not_applicable():
    assert HOOK_PI_STATUS["worktree_permission_grant.sh"] == "n/a", (
        "worktree_permission_grant.sh's PreToolUse permissionDecision output has no target on "
        "Pi (README.md: 'No permission popups') — this must stay an explicit N/A, not silently "
        "absent from the inventory"
    )


def test_rtk_worktree_guard_is_explicitly_not_applicable():
    assert HOOK_PI_STATUS["rtk_worktree_guard.sh"] == "n/a", (
        "rtk_worktree_guard.sh works around Claude Code's compiled-in worktree guard refusing "
        "RTK-rewritten `rtk git` after EnterWorktree. Pi has no EnterWorktree tool and RTK ships "
        "no Pi hook, so neither half of the interaction exists there (docs/cross-harness.md §1). "
        "This must stay an explicit N/A row, not silently absent from the inventory"
    )


def test_handoff_guard_is_explicitly_not_applicable():
    assert HOOK_PI_STATUS["handoff_guard.py"] == "n/a", (
        "Pi-side handoff ownership and quota recovery are implemented natively in "
        "pi/extensions/handoff.ts (tool_call + after_provider_response); the Claude hook script "
        "is Claude-payload-shaped and is never spawned on Pi. This must stay an explicit N/A "
        "row, not silently absent from the inventory"
    )


@pytest.mark.parametrize("hook", ["skill_usage_record.sh", "skill_usage_flush.sh"])
def test_skill_usage_hooks_are_explicitly_not_applicable(hook):
    assert HOOK_PI_STATUS[hook] == "n/a", (
        f"{hook} measures runtime Skill invocations inside a dispatched subagent — an observable "
        "Pi structurally lacks: no Skill tool exists in any Pi process, dispatched children get "
        "skill bodies preloaded into their system prompt (pi/extensions/agent-spec.ts), and "
        "child pi.exec processes expose no events to the parent. This must stay an explicit "
        "N/A row (docs/pi-port.md §1, §4), not silently re-deferred on a "
        "capability-arrival rationale"
    )


def test_no_pi_argument_substitution_hazard_in_commands():
    """Every $-token Pi's substituteArgs regex would match, across commands/*.md and
    shared/**/*.md, must be exactly `$ARGUMENTS` — the one substitution swe-workbench's
    commands are written to expect.

    This allowlists the single legal token rather than blocklisting known-bad ones: `$@`,
    `$1`, `${2:-x}`, `${@:1:2}` all trip this without being enumerated, and so does any
    alternation Pi adds to the regex later. `$0` is the hazard this guard was
    written for — Pi replaces it with the empty string, silently corrupting any awk script
    that uses `$0` as its whole-record variable. The fix is `$(0)`, valid in every awk and
    invisible to this regex; see the comment above `PI_SUBSTITUTE_ARGS_RE`.
    """
    violations = []
    paths = sorted(COMMANDS_DIR.glob("*.md")) + sorted(SHARED_DIR.rglob("*.md"))
    for path in paths:
        body, body_start_line = _body_after_frontmatter(path)
        for match in PI_SUBSTITUTE_ARGS_RE.finditer(body):
            if match.group(0) != "$ARGUMENTS":
                line_no = body_start_line + body.count("\n", 0, match.start())
                violations.append(f"{path.relative_to(ROOT)}:{line_no}: {match.group(0)!r}")
    assert not violations, (
        "Pi's substituteArgs (dist/core/prompt-templates.js, "
        "@earendil-works/pi-coding-agent@0.84.3) would rewrite these tokens — every "
        "alternative it matches other than literal `$ARGUMENTS` is replaced with the "
        "matched positional arg or, if unset, the empty string, silently corrupting the "
        "command body when swe-workbench's own commands are loaded as Pi prompt templates. "
        "Use `$(0)` (or otherwise avoid a bare `$<digits>`/`$@`/`${...}` token) instead:\n"
        + "\n".join(f"  {v}" for v in violations)
    )


def test_pi_extension_wires_commands_as_prompt_paths():
    """Smoke check only — flagged honestly as text-not-behaviour.

    tests/test_pi_extension.py's test_resources_discover_returns_exactly_the_skills_and_commands_dirs
    already exercises this wiring behaviourally (it drives the real extension through Node and
    asserts exact equality on the resources_discover result) — but that test is `@requires_node`
    and skips locally on Node < 22, and CI's Node pin could itself be removed or narrowed by a
    future change to .github/workflows/pr.yml without this repo's own tests objecting. This
    assertion has no such dependency: it only proves the wiring line is present in source, so the
    `promptPaths: [join(root, "commands")]` wiring in pi/extensions/index.ts keeps *some* coverage
    — text, not behaviour — even in a pytest-only run where Node isn't available.
    """
    text = PI_EXTENSIONS_INDEX.read_text(encoding="utf-8")
    assert "promptPaths" in text
    assert 'join(root, "commands")' in text


# ---------------------------------------------------------------------------
# ask_user_question schema-as-data ratchet. Pins pi/extensions/ask-user.ts's parameters to a
# plain JSON-Schema object literal — never a TypeBox value import — since
# @earendil-works/pi-ai's constrained-sampling.js (getJsonSchemaToolParameters, ~line 111 as of
# pi-coding-agent@0.84.3) returns `tool.parameters` verbatim to the provider and nothing on the
# registration path (dist/core/tools/tool-definition-wrapper.js) runs TypeBox's
# Value.Check/Compile against it. Re-diff that citation directly if this test ever needs to
# change: `grep -n getJsonSchemaToolParameters` against the installed pi-ai package.
# ---------------------------------------------------------------------------

_ASK_USER_SCHEMA_DRIVER = """
import { pathToFileURL } from "node:url";

const mod = await import(pathToFileURL(process.argv[2]).href);
let registered;
const stubPi = { registerTool(tool) { registered = tool; } };
mod.registerAskUser(stubPi);
console.log(JSON.stringify({ parameters: registered.parameters, hasPromptSnippet: typeof registered.promptSnippet === "string" && registered.promptSnippet.length > 0 }));
"""

ASK_USER_TS = EXTENSIONS_DIR / "ask-user.ts"


@requires_node
def test_ask_user_question_parameters_is_a_plain_json_schema_object():
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "ask-user-schema-dump.mjs"
        driver.write_text(_ASK_USER_SCHEMA_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(ASK_USER_TS)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    parameters = dumped["parameters"]
    assert isinstance(parameters, dict), "parameters must serialize as a plain JSON object"
    assert parameters.get("type") == "object"
    assert "questions" in parameters.get("properties", {})
    assert dumped["hasPromptSnippet"] is True, (
        "custom tools are omitted from the system prompt's Available tools section without a "
        "promptSnippet — ask_user_question must always carry one"
    )


def test_ask_user_ts_has_no_typebox_import():
    text = ASK_USER_TS.read_text(encoding="utf-8")
    assert '"typebox"' not in text and "'typebox'" not in text, (
        "ask-user.ts must derive its parameter type from the SDK's own ToolDefinition re-export, "
        "never by importing typebox directly — see the file's own module docstring for why"
    )


def test_ask_user_prompt_guidelines_offer_free_text_other():
    """The guideline forbidding a free-text "Other" is retracted alongside the
    feature — otherwise the model is instructed not to use the row the tool just added."""
    text = ASK_USER_TS.read_text(encoding="utf-8")
    assert "Never fabricate" not in text, (
        'the "Never fabricate a free-text Other option" guideline must be removed once the '
        "tool appends an Other row itself"
    )
    assert "appended automatically" in text, (
        "the replacement guideline must tell the caller the Other row is automatic"
    )


# ---------------------------------------------------------------------------
# task-tool dispatcher (agent-spec.ts + subagent.ts). Layering boundary, translation-table
# exhaustiveness, and a live zero-LLM probe of the --exclude-tools recursion guard.
# ---------------------------------------------------------------------------

AGENT_SPEC_TS = EXTENSIONS_DIR / "agent-spec.ts"
MODEL_POLICY_TS = EXTENSIONS_DIR / "model-policy.ts"
SUBAGENT_TS = EXTENSIONS_DIR / "subagent.ts"
BIN_SCRIPTS_TS = EXTENSIONS_DIR / "bin-scripts.ts"


def test_agent_spec_ts_never_references_pi():
    """agent-spec.ts is the domain layer for the task tool: it may read this plugin's own
    agents/*.md and skills/*/SKILL.md files, but must never reference the Pi SDK or spawn a
    process — that's subagent.ts's job. Stricter than the generic bare-specifier test above (which
    permits `import type`): this scans the whole file text, so it would also catch a stray
    reference in a comment or a future non-import usage, not just an import statement."""
    text = AGENT_SPEC_TS.read_text(encoding="utf-8")
    assert "pi-coding-agent" not in text, "agent-spec.ts must not reference the Pi SDK at all"
    assert "node:child_process" not in text, "agent-spec.ts must not spawn processes — that is subagent.ts's job"


def test_model_policy_ts_never_references_pi():
    """model-policy.ts is the domain layer for dispatch-policy resolution: pure data and pure
    functions, no Pi SDK reference and no process spawning — subagent.ts owns querying
    ctx.modelRegistry and everything else that touches Pi. Same posture, same test shape, as
    test_agent_spec_ts_never_references_pi above."""
    text = MODEL_POLICY_TS.read_text(encoding="utf-8")
    assert "pi-coding-agent" not in text, "model-policy.ts must not reference the Pi SDK at all"
    assert "node:child_process" not in text, "model-policy.ts must not spawn processes — that is subagent.ts's job"


def test_bin_scripts_ts_never_references_pi():
    """bin-scripts.ts is the domain layer for the generated bin/ inventory preamble section:
    pure text generation from node:fs/node:path only, no Pi SDK reference and no process
    spawning — index.ts owns composing it into the system prompt. Same posture, same test
    shape, as test_agent_spec_ts_never_references_pi above."""
    text = BIN_SCRIPTS_TS.read_text(encoding="utf-8")
    assert "pi-coding-agent" not in text, "bin-scripts.ts must not reference the Pi SDK at all"
    assert "node:child_process" not in text, "bin-scripts.ts must not spawn processes — that is index.ts's job"


_TRANSLATION_TABLE_DRIVER = """
import { pathToFileURL } from "node:url";
const [, , toolVocabPath, agentSpecPath] = process.argv;
const toolVocab = await import(pathToFileURL(toolVocabPath).href);
const agentSpec = await import(pathToFileURL(agentSpecPath).href);
console.log(JSON.stringify({
  renameKeys: toolVocab.RENAME_TABLE.map(([cc]) => cc),
  dropTokens: [...agentSpec.DROP_TOKENS],
}));
"""


@requires_node
def test_task_tool_translation_table_is_exhaustive_over_tool_tokens():
    """Every token in TOOL_TOKENS (the live inventory of agents/*.md `tools:` values) must have
    a mapping — via RENAME_TABLE (rename) or DROP_TOKENS (drop) — so a future 8th/9th tool token
    can't silently fall through translateToolTokens un-mapped. The reverse direction is checked
    too, but with one documented exception: RENAME_TABLE carries `LS` for tool-vocab.ts's general
    CC->Pi prose even though no agent's `tools:` frontmatter currently grants LS — a real Pi
    rename target, not drift, so it is the one allowed extra rather than asserted away."""
    import tempfile

    node = shutil.which("node")
    assert node is not None
    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "translation-table-dump.mjs"
        driver.write_text(_TRANSLATION_TABLE_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(EXTENSIONS_DIR / "tool-vocab.ts"), str(AGENT_SPEC_TS)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    mapped = set(dumped["renameKeys"]) | set(dumped["dropTokens"])

    missing = TOOL_TOKENS - mapped
    assert not missing, f"TOOL_TOKENS not covered by RENAME_TABLE/DROP_TOKENS: {sorted(missing)}"

    extra = mapped - TOOL_TOKENS
    assert extra == {"LS"}, (
        "RENAME_TABLE/DROP_TOKENS carries tokens beyond agents/*.md's live TOOL_TOKENS vocabulary "
        f"other than the known LS entry (see this test's docstring): {sorted(extra)}"
    )


_REAL_AGENTS_PARSE_DRIVER = """
import { pathToFileURL } from "node:url";
const [, , agentSpecPath, root] = process.argv;
const mod = await import(pathToFileURL(agentSpecPath).href);

const out = {};
for (const name of mod.listAgentNames(root)) {
  try {
    const spec = mod.readAgentSpec(root, name);
    const translated = mod.translateToolTokens(spec.tools);
    out[name] = { ok: true, toolCount: translated.length };
  } catch (err) {
    out[name] = { ok: false, message: String(err && err.message) };
  }
}
console.log(JSON.stringify(out));
"""


@requires_node
def test_real_agents_parse_and_translate_without_throwing():
    """Drives the REAL hand-rolled TS parser (readAgentSpec/translateToolTokens) against every
    actual agents/*.md file on disk — not the synthetic fixtures test_pi_extension.py's parser
    tests use, and not validate.py's separate lenient Python parser (which the exhaustiveness
    ratchets above cross-check against instead of the TS one). A frontmatter edit that's valid
    under the Python parser's rules but breaks an assumption the TS regex parser makes (e.g. a
    block-style `tools:` sequence instead of the assumed inline comma string) would otherwise
    stay CI-green and only surface as a runtime throw the first time that agent is actually
    dispatched via `task` — the exact 'frontmatter drift should fail CI, not silently break at
    dispatch time' failure mode this repo's Pi port is designed to avoid."""
    import tempfile

    node = shutil.which("node")
    assert node is not None
    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "real-agents-parse-dump.mjs"
        driver.write_text(_REAL_AGENTS_PARSE_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(AGENT_SPEC_TS), str(ROOT)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped, "no agents/*.md files were discovered — listAgentNames or ROOT is likely wrong"
    failures = {name: r["message"] for name, r in dumped.items() if not r["ok"]}
    assert not failures, f"real agents/*.md files failed to parse/translate via the TS parser: {failures}"


_FULL_KNOWN_EFFORTS = {"low", "medium", "high", "xhigh", "max"}

_MODEL_POLICY_DUMP_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
console.log(JSON.stringify({
  knownTiers: mod.KNOWN_MODEL_TIERS,
  knownEfforts: mod.KNOWN_EFFORTS,
  supportedProviders: mod.SUPPORTED_PROVIDERS,
  defaultTierEffort: mod.DEFAULT_TIER_EFFORT,
  policy: mod.MODEL_POLICY,
}));
"""


@pytest.fixture(scope="module")
def model_policy_dump(tmp_path_factory):
    if _NODE_TOO_OLD:
        pytest.skip("requires Node >= 22")
    driver = tmp_path_factory.mktemp("pi-model-policy-dump") / "dump.mjs"
    driver.write_text(_MODEL_POLICY_DUMP_DRIVER, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run(
        [node, "--experimental-strip-types", str(driver), str(MODEL_POLICY_TS)],
        capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
    )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    return json.loads(result.stdout)


@requires_node
def test_model_policy_is_exhaustive_over_known_tiers_and_efforts(model_policy_dump):
    """model-policy.ts's own KNOWN_MODEL_TIERS must equal the live MODEL_TIERS ratchet,
    KNOWN_EFFORTS must equal the full 5-value portable-effort vocabulary, and MODEL_POLICY must
    cover all 5 providers x 3 tiers x 5 efforts with no gap — an uncovered cell would silently
    resolve to undefined (parent-model fallback) for that cell only, which is easy to miss
    without an exhaustiveness check."""
    assert set(model_policy_dump["knownTiers"]) == MODEL_TIERS, (
        f"model-policy.ts's KNOWN_MODEL_TIERS ({sorted(model_policy_dump['knownTiers'])}) has "
        f"drifted from the live agents/*.md inventory ({sorted(MODEL_TIERS)})"
    )
    assert set(model_policy_dump["knownEfforts"]) == _FULL_KNOWN_EFFORTS, (
        f"model-policy.ts's KNOWN_EFFORTS ({sorted(model_policy_dump['knownEfforts'])}) has "
        f"drifted from the full portable-effort vocabulary ({sorted(_FULL_KNOWN_EFFORTS)})"
    )
    assert set(model_policy_dump["supportedProviders"]) == set(PROVIDER_DATA_FILES), (
        f"model-policy.ts's SUPPORTED_PROVIDERS ({sorted(model_policy_dump['supportedProviders'])}) "
        f"has drifted from this test's PROVIDER_DATA_FILES inventory ({sorted(PROVIDER_DATA_FILES)})"
    )
    for provider, tiers in model_policy_dump["policy"].items():
        assert set(tiers) == MODEL_TIERS, (
            f"MODEL_POLICY[{provider!r}] covers {sorted(tiers)}, missing "
            f"{sorted(MODEL_TIERS - set(tiers))} — an uncovered tier silently falls back to the "
            "parent's model for that provider only"
        )
        for tier, cell in tiers.items():
            thinking_keys = set(cell["thinking"])
            assert thinking_keys == _FULL_KNOWN_EFFORTS, (
                f"MODEL_POLICY[{provider!r}][{tier!r}].thinking covers {sorted(thinking_keys)}, "
                f"missing {sorted(_FULL_KNOWN_EFFORTS - thinking_keys)} — an uncovered effort "
                "silently resolves to undefined thinking for that cell only"
            )


# The default matrix (docs/cost-tiers.md's "On the Pi Coding Agent" table),
# reproduced by feeding DEFAULT_TIER_EFFORT[tier] through MODEL_POLICY[provider][tier].thinking —
# this is the one source of truth the matrix is asserted against, not a second hand-copied table.
_TICKET_DEFAULT_MATRIX = {
    "anthropic": {
        "opus": ("claude-opus-5-5", "high"),
        "sonnet": ("claude-sonnet-5-5", "xhigh"),
        "haiku": ("claude-haiku-5-5", "high"),
    },
    "openai-codex": {
        "opus": ("gpt-6-astra", "high"),
        "sonnet": ("gpt-6.1-terra", "xhigh"),
        "haiku": ("gpt-6-luna", "high"),
    },
    "zai": {
        "opus": ("glm-5.3", "max"),
        "sonnet": ("glm-5.3", "high"),
        "haiku": ("glm-5.3-highspeed", "high"),
    },
    "google": {
        "opus": (["gemini-4-argon", "gemini-3.1-pro-preview"], "high"),
        "sonnet": (["gemini-3.8-flash", "gemini-3.7-flash"], "high"),
        "haiku": ("gemini-3.5-flash-lite", "high"),
    },
    "antigravity": {
        "opus": (["gemini-4-argon", "gemini-3.1-pro-preview"], "high"),
        "sonnet": (["gemini-3.8-flash", "gemini-3.7-flash"], "high"),
        "haiku": ("gemini-3.5-flash-lite", "high"),
    },
}


@requires_node
def test_default_tier_effort_reproduces_ticket_matrix(model_policy_dump):
    default_effort = model_policy_dump["defaultTierEffort"]
    for provider, tiers in _TICKET_DEFAULT_MATRIX.items():
        for tier, (model_id, thinking) in tiers.items():
            cell = model_policy_dump["policy"][provider][tier]
            effort = default_effort[tier]
            assert cell["model"] == model_id, (
                f"MODEL_POLICY[{provider!r}][{tier!r}].model: expected {model_id!r}, got {cell['model']!r}"
            )
            assert cell["thinking"][effort] == thinking, (
                f"MODEL_POLICY[{provider!r}][{tier!r}].thinking[{effort!r}]: expected {thinking!r}, "
                f"got {cell['thinking'][effort]!r}"
            )


@requires_node
def test_zai_thinking_tables_use_real_rungs_and_keep_opus_strictly_deeper(model_policy_dump):
    """Full-table pin for all three zai cells, not just the two ticket-pinned default-effort
    points test_default_tier_effort_reproduces_ticket_matrix already covers. The pinned catalog's
    glm-5.3 (and glm-5.3-highspeed) only support real `low`/`high`/`max` thinking rungs — no
    `medium`/`xhigh` — so every table value must stay within that set (unlike anthropic/codex/
    google, which emit a clamp-equivalent value for every nominal effort, zai's tables are
    deliberately biased so one shared model, glm-5.3, can serve both the opus and sonnet tier at
    different real depths). opus's table is biased toward the deeper real rungs; sonnet's stays
    at the shallower ones, including a deliberate `max -> high` cap (not `max`) so opus remains
    strictly deeper than sonnet even under the Full dispatch profile's forced portable `max` —
    haiku is a distinct model (glm-5.3-highspeed) so it is free to use the full real ladder."""
    real_rungs = {"low": 0, "high": 1, "max": 2}
    opus = model_policy_dump["policy"]["zai"]["opus"]["thinking"]
    sonnet = model_policy_dump["policy"]["zai"]["sonnet"]["thinking"]
    haiku = model_policy_dump["policy"]["zai"]["haiku"]["thinking"]
    assert opus == {
        "low": "high", "medium": "max", "high": "max", "xhigh": "max", "max": "max",
    }
    assert sonnet == {
        "low": "low", "medium": "low", "high": "high", "xhigh": "high", "max": "high",
    }
    assert haiku == {
        "low": "low", "medium": "high", "high": "high", "xhigh": "max", "max": "max",
    }
    for effort in ("low", "medium", "high", "xhigh", "max"):
        assert opus[effort] in real_rungs, f"zai.opus.thinking[{effort!r}] = {opus[effort]!r} is not a real glm-5.3 rung"
        assert sonnet[effort] in real_rungs, f"zai.sonnet.thinking[{effort!r}] = {sonnet[effort]!r} is not a real glm-5.3 rung"
        assert real_rungs[opus[effort]] > real_rungs[sonnet[effort]], (
            f"zai.opus.thinking[{effort!r}] = {opus[effort]!r} must be strictly deeper than "
            f"zai.sonnet.thinking[{effort!r}] = {sonnet[effort]!r} — this is the one axis left to "
            "keep the two tiers distinguishable on a shared model, including at the Full dispatch "
            "profile's forced portable max"
        )


@requires_node
def test_google_thinking_tables_are_real_rungs_and_ordered_across_all_efforts(model_policy_dump):
    """Full-table pin for all three google cells, mirroring the zai verbatim pin: nearest-real-rung
    passthrough, no depth bias (distinct model per tier). Defaults land at high/high/high."""
    for provider in ("google", "antigravity"):
        assert model_policy_dump["policy"][provider]["opus"]["thinking"] == {
            "low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high",
        }
        assert model_policy_dump["policy"][provider]["sonnet"]["thinking"] == {
            "low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high",
        }
        assert model_policy_dump["policy"][provider]["haiku"]["thinking"] == {
            "low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high",
        }


@requires_node
def test_gemini_row_is_defined_once_for_google_and_antigravity(model_policy_dump):
    """google and antigravity resolve through the same pinned google.json catalog, so their row
    has one source in model-policy.ts — a Gemini bump is a one-place edit that cannot half-land.
    Divergence stays possible by spreading the shared row and overriding a tier; the per-provider
    pins above still assert each provider's resolved cells independently."""
    text = MODEL_POLICY_TS.read_text(encoding="utf-8")
    ids = set()
    for cell in model_policy_dump["policy"]["google"].values():
        ids.update([cell["model"]] if isinstance(cell["model"], str) else cell["model"])
    for model_id in sorted(ids):
        count = text.count(f'"{model_id}"')
        assert count == 1, (
            f'model-policy.ts spells "{model_id}" {count} times — google and antigravity must '
            "share one Gemini row definition, not two literal copies"
        )


# Verbatim filenames from the bundled Pi SDK's own provider-data directory (see
# _pi_ai_provider_data_dir below) — the file each SUPPORTED_PROVIDERS entry's catalog lives in.
PROVIDER_DATA_FILES = {
    "anthropic": "anthropic.json",
    "openai-codex": "openai-codex.json",
    "zai": "zai.json",
    "google": "google.json",
    "antigravity": "google.json",
}


def _pi_ai_provider_data_dir():
    """Locates the bundled `@earendil-works/pi-ai` package's provider-data directory — the
    installed peer's own catalog, pinned to this repo's package.json devDependency. Tries the
    nested path npm produces when pi-ai is NOT independently hoisted to top-level node_modules
    (pi-coding-agent's own nested node_modules) first, then a top-level hoisted path as a
    fallback for an npm resolution that hoists it instead — same two-path posture as any other
    npm install topology this repo doesn't control."""
    nested = (
        ROOT / "node_modules" / "@earendil-works" / "pi-coding-agent" / "node_modules"
        / "@earendil-works" / "pi-ai" / "dist" / "providers" / "data"
    )
    if nested.is_dir():
        return nested
    hoisted = ROOT / "node_modules" / "@earendil-works" / "pi-ai" / "dist" / "providers" / "data"
    if hoisted.is_dir():
        return hoisted
    return None


_PI_AI_DATA_DIR = _pi_ai_provider_data_dir()

if _PI_AI_DATA_DIR is None and os.environ.get("CI"):
    pytest.fail(
        "the pinned Pi catalog (node_modules/@earendil-works/pi-coding-agent's nested "
        "@earendil-works/pi-ai, or a hoisted install) was not found in CI — the pytest job must "
        "run `npm ci` before this test can verify MODEL_POLICY's exact ids against the real "
        "catalog; check the pytest job's npm ci step",
        pytrace=False,
    )

requires_pi_ai_catalog = pytest.mark.skipif(
    _PI_AI_DATA_DIR is None, reason="requires `npm ci` (node_modules/@earendil-works/pi-ai's bundled provider data)"
)


@requires_node
@requires_pi_ai_catalog
def test_model_policy_ids_exist_in_pinned_catalog(model_policy_dump):
    """Every MODEL_POLICY cell names one or more exact ids — this asserts EVERY configured
    alternative actually exists in the bundled Pi SDK's own catalog data, not just that at least
    one does. A stale secondary fallback (one no longer present in the catalog) must fail here
    even while the primary id remains valid — a present primary must never mask a stale
    alternative that dispatch could still fall through to if the primary later disappears."""
    assert _PI_AI_DATA_DIR is not None  # narrows for the type checker; requires_pi_ai_catalog already gates this
    missing = []
    for provider, tiers in model_policy_dump["policy"].items():
        data_path = _PI_AI_DATA_DIR / PROVIDER_DATA_FILES[provider]
        data = json.loads(data_path.read_text(encoding="utf-8"))
        api = next(iter(data))
        # Catalog keys are model-kind-prefixed ("chat:claude-opus-5") from Pi 1.0 on; strip the
        # prefix so MODEL_POLICY's bare ids match under either shape.
        ids_on_catalog = {key.removeprefix("chat:") for key in data[api]}
        for tier, cell in tiers.items():
            models = cell["model"] if isinstance(cell["model"], list) else [cell["model"]]
            for model_id in models:
                if model_id not in ids_on_catalog:
                    missing.append(
                        f"MODEL_POLICY[{provider!r}][{tier!r}].model {model_id!r} not found in "
                        f"the pinned catalog ({data_path.relative_to(ROOT)})"
                    )
    assert not missing, "\n".join(missing)


# ---------------------------------------------------------------------------
# Normalized pinned-catalog golden ratchet (issue: advance MODEL_POLICY to current-generation
# ids). A catalog bump that adds, removes, or changes the policy-relevant metadata of ANY chat
# model — not only the ones MODEL_POLICY currently selects — must fail loudly with a
# provider-scoped diff, so acknowledging the change means editing the committed fixture (a
# reviewed source change), never an automatic rewrite or a runtime "pick the newest" heuristic.
# ---------------------------------------------------------------------------

PI_MODEL_CATALOG_FIXTURE_DIR = ROOT / "tests" / "fixtures" / "pi_model_catalog"

_PI_CATALOG_GOLDEN_DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , modelsJsPath, dataPath, logicalProvider, catalogSource] = process.argv;
const mod = await import(pathToFileURL(modelsJsPath).href);
const data = JSON.parse(readFileSync(dataPath, "utf8"));
const api = Object.keys(data)[0];
const entries = data[api];
const ids = Object.keys(entries)
  .filter((key) => key.startsWith("chat:"))
  .map((key) => key.slice("chat:".length))
  .sort();
const models = {};
for (const id of ids) {
  const model = entries[`chat:${id}`];
  models[id] = {
    input: model.input,
    reasoning: model.reasoning ?? false,
    thinkingLevels: mod.getSupportedThinkingLevels(model),
    cost: model.cost,
    contextWindow: model.contextWindow,
    maxTokens: model.maxTokens,
  };
}
console.log(JSON.stringify({
  schemaVersion: 1,
  logicalProvider,
  catalogSource,
  models,
}));
"""


def _pinned_catalog_snapshot(logical_provider: str) -> dict[str, object]:
    """Normalizes the pinned catalog file backing `logical_provider` into the golden schema —
    every chat model in that file, not only the ids MODEL_POLICY currently selects, so a newly
    added sibling fails this ratchet even when every configured policy id remains valid.
    `antigravity` is a logical provider only: it has no catalog file of its own and is always
    backed by `google.json`, recorded here as `catalogSource: "google"` rather than silently
    duplicated as if it were an independent source."""
    assert _PI_AI_DATA_DIR is not None  # callers gate on requires_pi_ai_catalog
    data_path = _PI_AI_DATA_DIR / PROVIDER_DATA_FILES[logical_provider]
    models_js = _PI_AI_DATA_DIR.parent.parent / "models.js"
    assert models_js.exists(), f"expected {models_js} alongside the pinned provider data"
    catalog_source = "google" if logical_provider == "antigravity" else logical_provider
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "pi-catalog-golden-dump.mjs"
        driver.write_text(_PI_CATALOG_GOLDEN_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [
                node, "--experimental-strip-types", str(driver),
                str(models_js), str(data_path), logical_provider, catalog_source,
            ],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    return json.loads(result.stdout)


def _format_pi_catalog_diff(logical_provider: str, expected: dict[str, object], actual: dict[str, object]) -> str:
    """Formats a committed-golden-vs-pinned-catalog mismatch: added/removed/changed model ids
    first (the single-glance signal a reviewer needs), then a full unified diff of the
    normalized payload for exact inspection."""
    expected_models = expected.get("models", {})
    actual_models = actual.get("models", {})
    added = sorted(set(actual_models) - set(expected_models))
    removed = sorted(set(expected_models) - set(actual_models))
    changed = sorted(
        model_id
        for model_id in set(expected_models) & set(actual_models)
        if expected_models[model_id] != actual_models[model_id]
    )
    expected_lines = json.dumps(expected, indent=2, sort_keys=True).splitlines(keepends=True)
    actual_lines = json.dumps(actual, indent=2, sort_keys=True).splitlines(keepends=True)
    diff = "".join(
        difflib.unified_diff(
            expected_lines, actual_lines,
            fromfile=f"committed/{logical_provider}.json",
            tofile=f"pinned/{logical_provider}.json",
        )
    )
    return (
        f"{logical_provider} catalog differs from committed golden\n"
        f"added IDs: {added}\n"
        f"removed IDs: {removed}\n"
        f"changed IDs: {changed}\n"
        f"{diff}"
    )


def test_pi_catalog_diff_reports_added_removed_and_changed_ids():
    """Pure-Python unit test for the golden-mismatch formatter — no Node, no pinned catalog,
    just the diff shape a reviewer sees when a provider catalog drifts from its committed
    fixture: which ids were added, which were removed, and which existing id's normalized
    metadata changed, followed by a full unified diff for exact inspection."""
    expected = {
        "schemaVersion": 1,
        "logicalProvider": "openai-codex",
        "catalogSource": "openai-codex",
        "models": {
            "old-model": {"cost": {"input": 1, "output": 2}},
            "same-model": {"cost": {"input": 1, "output": 2}},
        },
    }
    actual = {
        "schemaVersion": 1,
        "logicalProvider": "openai-codex",
        "catalogSource": "openai-codex",
        "models": {
            "new-model": {"cost": {"input": 1, "output": 2}},
            "same-model": {"cost": {"input": 1, "output": 3}},
        },
    }
    message = _format_pi_catalog_diff("openai-codex", expected, actual)
    assert "openai-codex catalog differs from committed golden" in message
    assert "added IDs: ['new-model']" in message
    assert "removed IDs: ['old-model']" in message
    assert "changed IDs: ['same-model']" in message
    assert "--- committed/openai-codex.json" in message
    assert "+++ pinned/openai-codex.json" in message


@requires_node
@requires_pi_ai_catalog
def test_pinned_pi_catalog_matches_committed_goldens():
    """Golden-snapshot ratchet: every pinned provider catalog (every chat model, not only the
    ids MODEL_POLICY currently selects) must match its committed fixture under
    tests/fixtures/pi_model_catalog/ exactly. A catalog add, remove, or policy-relevant
    metadata change fails here with a provider-scoped diff instead of landing unnoticed —
    acknowledging the change means editing the fixture, a reviewed source change, never an
    automatic rewrite. Reports every differing provider in one run, not just the first."""
    mismatches = []
    for logical_provider in PROVIDER_DATA_FILES:
        fixture_path = PI_MODEL_CATALOG_FIXTURE_DIR / f"{logical_provider}.json"
        expected = json.loads(fixture_path.read_text(encoding="utf-8"))
        actual = _pinned_catalog_snapshot(logical_provider)
        if expected != actual:
            mismatches.append(_format_pi_catalog_diff(logical_provider, expected, actual))
    assert not mismatches, "\n\n".join(mismatches)

    antigravity_expected = json.loads(
        (PI_MODEL_CATALOG_FIXTURE_DIR / "antigravity.json").read_text(encoding="utf-8")
    )
    antigravity_actual = _pinned_catalog_snapshot("antigravity")
    assert antigravity_expected["logicalProvider"] == "antigravity"
    assert antigravity_actual["logicalProvider"] == "antigravity"
    assert antigravity_expected["catalogSource"] == "google"
    assert antigravity_actual["catalogSource"] == "google"


_MODEL_POLICY_THINKING_DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , modelsJsPath, configJson] = process.argv;
const config = JSON.parse(configJson);
const mod = await import(pathToFileURL(modelsJsPath).href);
const efforts = ["low", "medium", "high", "xhigh", "max"];
const out = {};
for (const [dataPath, ids] of Object.entries(config)) {
  const data = JSON.parse(readFileSync(dataPath, "utf8"));
  const api = Object.keys(data)[0];
  for (const id of ids) {
    const model = data[api][`chat:${id}`] ?? data[api][id];
    if (!model) continue;
    const clamped = {};
    for (const effort of efforts) clamped[effort] = mod.clampThinkingLevel(model, effort);
    out[id] = { supported: mod.getSupportedThinkingLevels(model), clamped };
  }
}
console.log(JSON.stringify(out));
"""


@requires_node
@requires_pi_ai_catalog
def test_model_policy_thinking_levels_are_real_in_pinned_catalog(model_policy_dump):
    """Every MODEL_POLICY thinking value must be a real rung the target model actually
    supports, not merely a plausible-looking one — drives the REAL SDK's
    getSupportedThinkingLevels and clampThinkingLevel against the REAL pinned catalog for every
    configured model alternative in every cell, not just a first match. Anthropic, OpenAI Codex,
    Google, Antigravity, and Z.AI's haiku table must equal the SDK's own clamp resolution exactly
    (no bias, pinned table ≡ clamp). Z.AI's opus/sonnet tables are the deliberate exception: they
    intentionally bias thinking depth so one shared model (glm-5.3) can serve two tiers at
    different real depths — their strict-depth invariant is pinned separately by
    test_zai_thinking_tables_use_real_rungs_and_keep_opus_strictly_deeper, so this test only
    requires their values to be real rungs, not clamp-equivalent."""
    assert _PI_AI_DATA_DIR is not None  # narrows for the type checker; requires_pi_ai_catalog already gates this
    node = shutil.which("node")
    assert node is not None
    models_js = _PI_AI_DATA_DIR.parent.parent / "models.js"
    assert models_js.exists(), f"expected {models_js} alongside the pinned provider data"

    config: dict[str, list[str]] = {}
    for provider, tiers in model_policy_dump["policy"].items():
        data_path = str(_PI_AI_DATA_DIR / PROVIDER_DATA_FILES[provider])
        ids = config.setdefault(data_path, [])
        for cell in tiers.values():
            models = cell["model"] if isinstance(cell["model"], list) else [cell["model"]]
            for model_id in models:
                if model_id not in ids:
                    ids.append(model_id)

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "model-policy-thinking-dump.mjs"
        driver.write_text(_MODEL_POLICY_THINKING_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(models_js), json.dumps(config)],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    probed = json.loads(result.stdout)

    zai_biased_cells = {("zai", "opus"), ("zai", "sonnet")}
    missing = []
    mismatches = []
    for provider, tiers in model_policy_dump["policy"].items():
        for tier, cell in tiers.items():
            models = cell["model"] if isinstance(cell["model"], list) else [cell["model"]]
            for model_id in models:
                probe = probed.get(model_id)
                if probe is None:
                    missing.append(f"{provider}.{tier}: {model_id!r} not resolved in the pinned catalog")
                    continue
                for effort, level in cell["thinking"].items():
                    if level not in probe["supported"]:
                        mismatches.append(
                            f"MODEL_POLICY[{provider!r}][{tier!r}].thinking[{effort!r}] = {level!r} is "
                            f"not a real rung {model_id!r} supports ({probe['supported']})"
                        )
                        continue
                    if (provider, tier) in zai_biased_cells:
                        continue
                    if probe["clamped"][effort] != level:
                        mismatches.append(
                            f"MODEL_POLICY[{provider!r}][{tier!r}].thinking[{effort!r}] = {level!r} "
                            f"diverges from the SDK clamp's own resolution ({probe['clamped'][effort]!r}) "
                            f"for {model_id!r} — non-Z.AI-biased cells must emit the nearest real rung, "
                            "never a bias"
                        )
    assert not missing, "\n".join(missing)
    assert not mismatches, "\n".join(mismatches)


_TASK_SCHEMA_DRIVER = """
import { pathToFileURL } from "node:url";
const mod = await import(pathToFileURL(process.argv[2]).href);
let registered;
const stubPi = { registerTool(tool) { registered = tool; } };
mod.registerSubagent(stubPi, process.argv[3]);
console.log(JSON.stringify({
  parameters: registered.parameters,
  hasPromptSnippet: typeof registered.promptSnippet === "string" && registered.promptSnippet.length > 0,
  name: registered.name,
}));
"""


@requires_node
def test_task_tool_parameters_is_a_plain_json_schema_object():
    node = shutil.which("node")
    assert node is not None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "task-schema-dump.mjs"
        driver.write_text(_TASK_SCHEMA_DRIVER, encoding="utf-8")
        result = subprocess.run(
            [node, "--experimental-strip-types", str(driver), str(SUBAGENT_TS), tmp],
            capture_output=True, text=True, env=_CLEAN_ENV, timeout=30,
        )
    assert result.returncode == 0, f"driver failed: {result.stderr}"
    dumped = json.loads(result.stdout)
    assert dumped["name"] == "task"
    parameters = dumped["parameters"]
    assert isinstance(parameters, dict), "parameters must serialize as a plain JSON object"
    assert parameters.get("type") == "object"
    assert set(parameters.get("required", [])) == {"agent", "prompt"}
    assert dumped["hasPromptSnippet"] is True, (
        "custom tools are omitted from the system prompt's Available tools section without a "
        "promptSnippet — task must always carry one"
    )


_EXCLUDE_TOOLS_PROBE_WRAPPER = """
import {{ registerSubagent }} from {subagent_path};

export default function (pi) {{
  registerSubagent(pi, {root});
  pi.on("session_start", (event, ctx) => {{
    const active = pi.getActiveTools();
    process.stderr.write("PROBE_ACTIVE_TOOLS:" + JSON.stringify(active) + "\\n");
    ctx.shutdown();
  }});
}}
"""


def test_exclude_tools_structurally_prevents_task_tool_activation(tmp_path_factory):
    """Live-CLI, zero-model-call probe: registers the REAL task tool (subagent.ts's
    registerSubagent) via the real `pi` binary, and confirms `--exclude-tools task,subagent`
    keeps it out of pi.getActiveTools() — the exact mechanism subagent.ts's own argv relies on
    for its recursion guard (verified against dist/core/agent-session.js's isAllowedTool: an
    excluded tool is never added to the tool registry at construction time, so it cannot be
    resurrected from inside the child session). A session_start handler calls ctx.shutdown()
    before any prompt is sent — `pi -p` with zero message args never calls session.prompt(), so
    this makes no network or model call.

    No node_modules and no global `pi` install exists in this repo's pytest CI job today
    (only the separate typecheck-pi job runs `npm ci`, and no job installs `pi`
    globally) — this test provides real coverage on any developer machine with `pi` installed,
    and will start providing CI coverage automatically if a future CI change adds a `pi`
    install step to the pytest job. Skipping here is a documented, intentional trade-off, not a
    silent no-op.

    `run_probe` passes `--no-extensions` alongside its own explicit `--extension`: on a
    developer machine that has ever run `pi install git:github.com/lugassawan/swe-workbench`
    (e.g. to dogfood the Pi port), that install persists as a globally-discovered extension
    registering its own `task` tool, which collides with this probe's `task` tool registration.
    `--no-extensions` disables discovery of that pre-existing global registration while still
    honoring the explicit `--extension` path (per `pi --help`), keeping the probe hermetic."""
    pi_bin = shutil.which("pi")
    if pi_bin is None:
        pytest.skip("requires a global `pi` CLI on PATH — not provisioned in this repo's pytest CI job")

    wrapper = tmp_path_factory.mktemp("pi-exclude-tools-probe") / "probe.ts"
    wrapper.write_text(
        _EXCLUDE_TOOLS_PROBE_WRAPPER.format(
            subagent_path=json.dumps(str(SUBAGENT_TS)),
            root=json.dumps(str(ROOT)),
        ),
        encoding="utf-8",
    )

    def run_probe(exclude):
        args = [
            pi_bin, "-p", "--no-extensions", "--extension", str(wrapper),
            "--no-session", "--mode", "text",
        ]
        if exclude:
            args += ["--exclude-tools", "task,subagent"]
        result = subprocess.run(args, capture_output=True, text=True, env=dict(_CLEAN_ENV), timeout=30)
        assert result.returncode == 0, f"probe failed: {result.stderr}"
        marker = "PROBE_ACTIVE_TOOLS:"
        line = next((l for l in result.stderr.splitlines() if l.startswith(marker)), None)
        assert line is not None, f"probe never reported active tools; stderr={result.stderr!r}"
        return json.loads(line[len(marker):])

    with_task = run_probe(exclude=False)
    assert "task" in with_task, f"expected task active with no --exclude-tools, got {with_task}"

    excluded = run_probe(exclude=True)
    assert "task" not in excluded, f"--exclude-tools task,subagent failed to exclude task: {excluded}"


PI_DURABLE_PACKAGE = "@earendil-works/pi-durable"


def _package_json():
    return json.loads((ROOT / "package.json").read_text(encoding="utf-8"))


def test_pi_durable_is_pinned_exactly_in_every_site():
    """pi-durable is experimental and breaks between releases, so unlike the host SDK peers it
    gets no range at all: one exact version in devDependencies, the optional peer, and the
    constant the lazy loader checks at runtime."""
    pkg = _package_json()
    pin = pkg["devDependencies"][PI_DURABLE_PACKAGE]
    assert re.fullmatch(r"\d+\.\d+\.\d+", pin), f"expected an exact X.Y.Z pin, got {pin!r}"
    assert pkg["peerDependencies"][PI_DURABLE_PACKAGE] == pin
    assert pkg["peerDependenciesMeta"][PI_DURABLE_PACKAGE]["optional"] is True
    loader = (EXTENSIONS_DIR / "durable-sdk.ts").read_text(encoding="utf-8")
    assert f'export const PI_DURABLE_VERSION = "{pin}";' in loader


def test_pi_durable_never_moves_with_routine_dependency_updates():
    """An experimental opt-in engine must not turn a host SDK bump red, so it is bumped by hand."""
    config = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    npm = config[config.index("package-ecosystem: npm") :]
    assert f'ignore:\n      - dependency-name: "{PI_DURABLE_PACKAGE}"' in npm


def test_pi_durable_installed_version_matches_pin():
    manifest = ROOT / "node_modules" / "@earendil-works" / "pi-durable" / "package.json"
    if not manifest.exists():
        pytest.skip("node_modules not installed")
    installed = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    assert installed == _package_json()["devDependencies"][PI_DURABLE_PACKAGE]
