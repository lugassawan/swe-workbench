"""Structural tests for /review mode-routing (issue #172)."""
import re
from pathlib import Path

import pytest

REVIEW_PATH = Path(__file__).parent.parent / "commands" / "review.md"
SECURITY_REVIEW_PATH = Path(__file__).parent.parent / "commands" / "security-review.md"
COMMANDS_DIR = Path(__file__).parent.parent / "commands"
AGENTS_DIR = Path(__file__).parent.parent / "agents"


class TestReviewModeRouting:
    """Assert /review.md documents every routing rule from issue #172."""

    def test_argument_hint_advertises_mode(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
        assert match
        assert "--mode" in match.group(1)

    def test_all_modes_present(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        for mode in ("general", "security", "accessibility", "dependency", "performance", "tests",
                     "contributor-trust", "ux"):
            assert mode in text, f"--mode {mode} must be documented"

    def test_short_aliases_present(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        for alias in ("a11y", "deps", "perf", "sec", "trust"):
            assert alias in text, f"alias '{alias}' must be documented"

    def test_all_auditors_referenced(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        for agent in ("reviewer", "security-auditor", "accessibility-auditor",
                      "dependency-auditor", "performance-tuner", "test-reviewer",
                      "contributor-auditor", "product-designer"):
            assert agent in text, f"auditor '{agent}' must be referenced"

    def test_auto_inference_output_format(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        assert "Inferred mode:" in text
        assert "reason:" in text

    def test_explicit_mode_output_format(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        assert "(explicit)" in text

    def test_inference_rules_documented(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        # Manifest files for dependency mode
        for token in ("package.json", "Cargo.toml", "go.mod", "pyproject.toml"):
            assert token in text, f"{token} must appear in dependency-mode rules"
        # Frontend surfaces for a11y mode
        for token in ("jsx", "tsx", "aria-"):
            assert token in text
        # git diff --name-only must be used to drive inference
        assert "git diff --name-only" in text

    def test_inference_precedence_documented(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        # Locate each rule's bold header to assert precedence ordering is preserved
        indices = {
            name: text.find(f"**{name}**")
            for name in ("dependency", "security", "accessibility", "performance", "general")
        }
        assert all(v != -1 for v in indices.values()), \
            f"Missing bold rule header(s): {[k for k, v in indices.items() if v == -1]}"
        ordered = ["dependency", "security", "accessibility", "performance", "general"]
        for a, b in zip(ordered, ordered[1:]):
            assert indices[a] < indices[b], \
                f"Inference rule '{a}' must precede '{b}' in the document"

    def test_pr_mode_specialist_post_subflow_documented(self):
        """Since #499, postable specialist modes offer to post via workflow-pr-review-post
        (behind a confirmation gate) instead of always skipping inline-comment posting."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        lower = text.lower()
        assert "postable" in lower, \
            "PR-mode + --mode must document which specialist modes are postable"
        assert "swe-workbench:workflow-pr-review-post" in text, \
            "PR-mode + --mode specialist sub-flow must invoke swe-workbench:workflow-pr-review-post"

    def test_specialist_subflow_post_confirmation_uses_ask_user_question(self):
        """The post/skip confirmation must call AskUserQuestion with a valid schema, not a
        free-text 'reply post/skip' prompt."""
        import json as _json
        import re as _re
        text = REVIEW_PATH.read_text(encoding="utf-8")
        subflow_idx = text.find("## Specialist post sub-flow")
        assert subflow_idx != -1, "Specialist post sub-flow section not found"
        subflow_text = text[subflow_idx:]
        assert "AskUserQuestion" in subflow_text, (
            "Specialist post sub-flow must call AskUserQuestion for the post/skip confirmation — "
            "not a free-text 'reply post/skip' prompt"
        )
        assert "reply `post`" not in subflow_text.lower(), (
            "Specialist post sub-flow must not fall back to a free-text 'reply post' prompt"
        )
        json_match = _re.search(r"```json\s*(\{.*?\})\s*```", subflow_text, _re.DOTALL)
        assert json_match, "Specialist post sub-flow must contain a fenced JSON block for AskUserQuestion"
        parsed = _json.loads(json_match.group(1))
        assert "questions" in parsed and parsed["questions"], (
            "AskUserQuestion JSON block must have a non-empty 'questions' array"
        )

    def test_contributor_trust_signal_only_documented(self):
        """contributor-trust stays advisory-only — its own branch must state this,
        distinct from the postable specialist set."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        trust_idx = text.find("`--mode contributor-trust`")
        assert trust_idx != -1, "PR-mode contributor-trust branch not found"
        paragraph_end = text.find("\n\n", trust_idx)
        paragraph = text[trust_idx:paragraph_end if paragraph_end != -1 else None]
        assert "advisory" in paragraph.lower(), (
            "the contributor-trust paragraph itself must document its advisory-only, "
            "never-post contract"
        )
        assert "sub-flow below entirely" in paragraph or "skips the sub-flow" in paragraph, (
            "the contributor-trust paragraph must state it skips the postable sub-flow entirely"
        )

    def test_ux_in_postable_specialist_set(self):
        """ux must be enumerated in the postable specialist set (not just the mode table)."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        postable_idx = text.find("postable specialist value")
        assert postable_idx != -1, "postable specialist set sentence not found"
        # ux must appear in the same sentence/line as the postable set enumeration
        line_end = text.find("\n", postable_idx)
        assert "ux" in text[postable_idx:line_end], \
            "ux must be enumerated in the postable specialist set"

    def test_local_diff_mode_states_no_posting_prompt(self):
        """The ## Local-diff mode section must explicitly state that no posting prompt
        ever appears there, not just rely on the Specialist post sub-flow's exclusion
        clause to imply it (user-requested emphasis, PR #520)."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        local_diff_idx = text.find("## Local-diff mode")
        pr_mode_idx = text.find("## PR mode")
        assert local_diff_idx != -1 and pr_mode_idx != -1, "section headers not found"
        local_diff_text = text[local_diff_idx:pr_mode_idx]
        assert "no posting prompt" in local_diff_text.lower(), (
            "## Local-diff mode must explicitly state that no posting prompt appears in this mode"
        )

    def test_specialist_subflow_scope_line_names_all_exclusions(self):
        """The Specialist post sub-flow's scope line must name all three excluded paths
        (contributor-trust, local-diff mode, general mode) so the single-firing-condition
        claim is airtight, not just a two-way exclusion (user-requested emphasis, PR #520)."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        # "## Specialist post sub-flow" also appears as an inline backtick-quoted
        # cross-reference earlier (in the PR mode section) — anchor on the actual
        # ATX heading (start-of-line "## ") to skip past that inline mention.
        heading_match = re.search(r"^## Specialist post sub-flow$", text, re.MULTILINE)
        assert heading_match, "Specialist post sub-flow heading not found"
        subflow_idx = heading_match.start()
        paragraph_start = text.find("\n\n", subflow_idx) + 2  # skip past the heading's blank line
        paragraph_end = text.find("\n\n", paragraph_start)
        scope_text = text[paragraph_start:paragraph_end]
        assert "contributor-trust" in scope_text, "must exclude contributor-trust"
        assert "local-diff mode" in scope_text.lower(), "must exclude local-diff mode"
        assert "general mode" in scope_text.lower(), "must exclude general mode"

    def test_specialist_subflow_decision_gated_on_severity(self):
        """DECISION must be derived from Critical/High severity, not mere non-emptiness
        of FINDINGS[] — a run with only Low/Medium findings should APPROVE, mirroring
        the general reviewer's own convention (PR #520 review feedback)."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        subflow_idx = text.find("## Specialist post sub-flow")
        assert subflow_idx != -1, "Specialist post sub-flow section not found"
        subflow_text = text[subflow_idx:]
        assert "Critical, High" in subflow_text or "Critical|High" in subflow_text, (
            "Specialist post sub-flow must gate DECISION=COMMENT on at least one "
            "Critical/High severity finding, not on FINDINGS[] non-emptiness alone"
        )

    def test_specialist_subflow_passes_caller_tag(self):
        """The specialist sub-flow must pass CALLER_TAG (the mode name) to the posting
        core so its threads-cache file never collides with a concurrent general/followup
        review of the same PR (PR #520 review feedback)."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        subflow_idx = text.find("## Specialist post sub-flow")
        assert subflow_idx != -1, "Specialist post sub-flow section not found"
        assert "CALLER_TAG" in text[subflow_idx:], (
            "Specialist post sub-flow must pass CALLER_TAG to workflow-pr-review-post"
        )

    def test_specialist_subflow_uses_one_repo_source_for_state_and_run_dir_scope(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        subflow = text.split("\n## Specialist post sub-flow\n", 1)[1]
        assert 'PR_REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)' in subflow
        assert 'swe-workbench-repo-scope --repo "$PR_REPO"' in subflow
        assert (
            'swe-workbench-new-run-dir "review-${MODE}" "$PR" --repo "$PR_REPO"'
            in subflow
        )

    def test_specialist_subflow_passes_run_dir_as_auditor_scratch_boundary(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        step3 = text.split("3. Run the specialist auditor")[1].split(
            "4. **Prompt:**"
        )[0]
        assert "$RUN_DIR" in step3
        assert "materialized" in step3.lower()
        assert "/tmp" in step3
        assert "scratchpad" in step3.lower()

    def test_specialist_subflow_reaps_own_state_file(self):
        """The specialist sub-flow's own mode-scoped preflight JSON must be reaped via
        swe-workbench-clean-state-files in both the skip and post branches (PR #520 review feedback)."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        subflow_idx = text.find("## Specialist post sub-flow")
        assert subflow_idx != -1, "Specialist post sub-flow section not found"
        subflow_text = text[subflow_idx:]
        assert "swe-workbench-clean-state-files" in subflow_text, (
            "Specialist post sub-flow must reap its own ${PR}-review-${MODE}.json via "
            "swe-workbench-clean-state-files"
        )
        skip_idx = subflow_text.find("On **Skip**")
        post_idx = subflow_text.find("On `Post`")
        assert skip_idx != -1 and post_idx != -1, "Skip/Post branches not found"
        assert "swe-workbench-clean-state-files" in subflow_text[skip_idx:post_idx], (
            "The Skip branch must reap its own state file before tearing down the worktree"
        )
        assert "swe-workbench-clean-state-files" in subflow_text[post_idx:], (
            "The Post branch must reap its own state file before tearing down the worktree"
        )

    def test_existing_pr_mode_preserved(self):
        """Backward-compat: bare integer arg → PR mode still works."""
        text = REVIEW_PATH.read_text(encoding="utf-8")
        assert "[1-9][0-9]*" in text, "integer-arg PR-mode regex must survive"
        assert "swe-workbench:workflow-pr-review" in text


class TestSecurityReviewCommand:
    """Assert /security-review.md delegates directly to the security-auditor agent.

    The command is no longer a stub alias for /review --mode security. Slash
    commands cannot chain slash commands — the harness does not expand inner
    slash references. The command now handles diff resolution itself and
    delegates to the security-auditor subagent directly (issue #234).
    """

    def test_delegates_to_security_auditor(self):
        text = SECURITY_REVIEW_PATH.read_text(encoding="utf-8")
        assert "security-auditor" in text, \
            "security-review.md must delegate to the security-auditor subagent directly"

    def test_does_not_chain_slash_command(self):
        """Slash-command chaining silently no-ops in the Claude Code harness."""
        text = SECURITY_REVIEW_PATH.read_text(encoding="utf-8")
        assert "Delegate to `/review" not in text and "delegate to `/review" not in text, \
            "security-review.md must not chain /review — slash commands cannot chain slash commands"

    def test_pr_number_arg_documented(self):
        text = SECURITY_REVIEW_PATH.read_text(encoding="utf-8")
        assert "PR number" in text or "PR diff" in text or "gh pr diff" in text, \
            "security-review.md must document PR-number argument support"

    def test_frontmatter_preserved(self):
        text = SECURITY_REVIEW_PATH.read_text(encoding="utf-8")
        match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
        assert match
        assert "description:" in match.group(1)


class TestCommandOutputStanzas:
    """Assert every short command documented in issue #234 has an ## Output stanza."""

    @pytest.mark.parametrize("cmd", [
        "security-review.md",
        "cleanup-merged.md",
        "audit-codebase.md",
    ])
    def test_short_command_has_output_stanza(self, cmd):
        text = (COMMANDS_DIR / cmd).read_text(encoding="utf-8")
        assert "## Output" in text, f"{cmd} must have an ## Output stanza"


class TestContributorTrustMode:
    """Assert /review.md and agents/contributor-auditor.md satisfy issue #243 requirements."""

    CONTRIBUTOR_AUDITOR_PATH = AGENTS_DIR / "contributor-auditor.md"

    def test_contributor_trust_in_routing_table(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        assert "contributor-trust" in text, \
            "commands/review.md routing table must include contributor-trust mode"

    def test_trust_alias_in_routing_table(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        assert "`trust`" in text, \
            "commands/review.md must document 'trust' as a backtick-formatted alias in the routing table"

    def test_contributor_auditor_agent_referenced(self):
        text = REVIEW_PATH.read_text(encoding="utf-8")
        assert "contributor-auditor" in text, \
            "commands/review.md must reference the contributor-auditor agent"

    def test_contributor_trust_not_in_auto_inference(self):
        """contributor-trust is explicit-only — same posture as tests mode.

        The auto-inference numbered rules (1-5) must not include contributor-trust.
        It may appear in the explanatory note that follows the rules.
        """
        text = REVIEW_PATH.read_text(encoding="utf-8")
        rules_start = text.find("Apply these inference rules")
        rules_end = text.find("> **Note:**")
        assert rules_start != -1, "inference rules block not found"
        assert rules_end != -1, "> **Note:** block not found"
        inference_rules = text[rules_start:rules_end]
        assert "contributor-trust" not in inference_rules, \
            "contributor-trust must not appear in the numbered auto-inference rules (explicit-only mode)"

    def test_contributor_auditor_agent_file_exists(self):
        assert self.CONTRIBUTOR_AUDITOR_PATH.exists(), \
            "agents/contributor-auditor.md must exist"

    @pytest.mark.parametrize("field,value", [
        ("name", "contributor-auditor"),
        ("model", "sonnet"),
    ])
    def test_contributor_auditor_frontmatter(self, field, value):
        text = self.CONTRIBUTOR_AUDITOR_PATH.read_text(encoding="utf-8")
        match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
        assert match, "agents/contributor-auditor.md must have frontmatter"
        assert f"{field}: {value}" in match.group(1), \
            f"frontmatter must contain '{field}: {value}'"

    def test_contributor_auditor_reachable_via(self):
        text = self.CONTRIBUTOR_AUDITOR_PATH.read_text(encoding="utf-8")
        assert "**Reachable via:**" in text, \
            "contributor-auditor.md must declare **Reachable via:**"
        assert "contributor-trust" in text, \
            "contributor-auditor.md Reachable via must reference --mode contributor-trust"

    def test_contributor_auditor_four_lenses(self):
        text = self.CONTRIBUTOR_AUDITOR_PATH.read_text(encoding="utf-8")
        for lens in ("Author signal", "Diff signal", "Repo posture", "Pattern risk"):
            assert lens in text, \
                f"contributor-auditor.md must document the '{lens}' lens"

    def test_contributor_auditor_merge_confidence_footer(self):
        text = self.CONTRIBUTOR_AUDITOR_PATH.read_text(encoding="utf-8")
        assert "Merge confidence" in text, \
            "contributor-auditor.md must describe the Merge confidence footer"

    def test_contributor_auditor_read_only_enforcement(self):
        text = self.CONTRIBUTOR_AUDITOR_PATH.read_text(encoding="utf-8")
        assert "Read-only" in text or "read-only" in text, \
            "contributor-auditor.md must have a read-only enforcement section"

    def test_contributor_auditor_advisory_only(self):
        text = self.CONTRIBUTOR_AUDITOR_PATH.read_text(encoding="utf-8")
        lower = text.lower()
        assert "no comment" in lower or "advisory" in lower or "never post" in lower or \
               "does not post" in lower or "never comments" in lower, \
            "contributor-auditor.md must state it never posts to the PR"


class TestAgentReachableVia:
    """Assert every agent file declares its entry-point via **Reachable via:** annotation."""

    def test_all_agents_have_reachable_via(self):
        for agent_file in sorted(AGENTS_DIR.glob("*.md")):
            text = agent_file.read_text(encoding="utf-8")
            assert "**Reachable via:**" in text, \
                f"{agent_file.name} must have a '**Reachable via:**' annotation"


class TestAutoModeIsAlwaysGeneral:
    """With no --mode the general reviewer runs; specialist rules only suggest deeper passes."""

    def _step_2(self) -> str:
        text = REVIEW_PATH.read_text(encoding="utf-8")
        return text[text.index("## Step 2"):text.index("## Local-diff mode")]

    def test_omitted_mode_resolves_to_general_for_local_and_pr(self):
        step = self._step_2()
        assert "always resolves to `general`" in step
        assert "Inferred mode: general — reason:" in step
        assert "PR mode:" in step and "Local-diff mode:" in step

    def test_specialist_matches_are_suggestions_not_routes(self):
        step = self._step_2()
        assert "Deeper pass available: --mode" in step
        assert "report every match" in step
        assert "first match wins" not in step


class TestDeeperPassSuggestionRules:
    """A suggestion replaces nothing, so the rules must not stay as narrow as exclusive routes."""

    def _rule(self, name: str) -> str:
        text = REVIEW_PATH.read_text(encoding="utf-8")
        return next(line for line in text.splitlines() if re.match(rf"\d\. \*\*{name}\*\*", line))

    @pytest.mark.parametrize("name", ["dependency", "accessibility"])
    def test_one_matching_file_is_enough(self, name):
        rule = self._rule(name)
        assert "ANY changed file" in rule and "ALL changed files" not in rule

    def test_performance_has_no_size_cap(self):
        assert "200 lines" not in self._rule("performance")


def _section(start: str, end: str) -> str:
    """Slice between two real headings; both are also mentioned inline earlier in the file."""
    text = REVIEW_PATH.read_text(encoding="utf-8")
    first = re.search(rf"^{start}$", text, re.MULTILINE).start()
    return text[first:re.search(rf"^{end}$", text, re.MULTILINE).start()]


def test_mode_lines_open_the_local_report_and_precede_the_pr_review():
    """A fresh session skipped them when the report format never asked for them."""
    assert "Open the report with the Step 2 lines, verbatim" in _section("## Local-diff mode", "## PR mode")
    assert "Print the Step 2 lines before invoking" in _section("## PR mode", "## Specialist post sub-flow")


def test_accessibility_suggestion_reads_the_matching_files_own_diff():
    """Markup quoted in a README must not turn a stylesheet tweak into an accessibility pass."""
    assert "that file's own diff includes interactive markup" in _section("## Step 2.*", "## Local-diff mode")


def test_pr_mode_report_opens_with_the_mode_lines():
    """Asking only for an early print was skipped by a fresh session."""
    assert "open your final report with them" in _section("## PR mode", "## Specialist post sub-flow")
