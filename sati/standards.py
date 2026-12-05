"""Engineering standard for every agent that writes code, and the gate that enforces it.

Section 16 of the programme brief: code from any Sati agent must read like the
work of an experienced engineer, and the Master must treat that as an acceptance
criterion. Remits (``sati.remits``) only cover a few dozen agents, so the
standard is given to every agent in a phase that can edit code, and the quality
gate goes to the verifier with the acceptance criteria. An unmet gate criterion
goes through the same fix-and-re-check round as any other unmet criterion.
"""

from __future__ import annotations

from sati.models import EDIT_PHASES, AgentSpec, Phase

CODE_QUALITY_STANDARD = (
    "Code quality standard: read the surrounding code first and follow its conventions, "
    "layout and style; reuse what exists instead of duplicating it. Make the smallest change "
    "that meets the request. Use names that say what a thing holds or does, keep functions "
    "focused and nesting shallow, and add an abstraction only when a second use needs it. "
    "Validate input at boundaries; handle errors explicitly and never swallow them. No "
    "hard-coded secrets, paths or settings. Comment only what the code cannot say. No "
    "placeholder or fake implementations, no unused code or debug output. New behaviour "
    "needs tests covering edge cases and error paths; your task says who writes them. You "
    "cannot run commands: the Master runs the test suite after your work, so never claim "
    "that tests pass; say which tests you added and what they check."
)

# Agents in an edit phase whose deliverable is a report, decision or prose, not code.
# The standard tells its reader to write tests and code; a role that delivers a
# verdict or a document should not be steered towards that. Code reviewers keep
# the standard: it is the bar they judge code against.
NON_CODE_ROLES: frozenset[str] = frozenset({
    # verdicts, sign-offs and assessments
    "product-acceptance-agent", "software-lifecycle-manager",
    "architecture-compliance-reviewer", "usability-tester", "compliance-officer",
    "penetration-tester", "ai-safety-reviewer", "release-approval-agent",
    "deployment-readiness-reviewer", "resource-utilisation-analyst",
    "technical-debt-analyst",
    # QA planning and defect reporting
    "qa-manager", "qa-analyst", "manual-tester", "bug-detector", "bug-reporter",
    "test-coverage-analyst",
    # documentation
    "documentation-agent", "api-docs-writer", "technical-writer", "changelog-writer",
    "onboarding-guide-writer", "knowledge-base-curator", "support-runbook-writer",
    "user-manual-writer",
    # academic writing and review (their own gate is sati.academic.ACADEMIC_GATE_CRITERIA)
    "manuscript-editor", "citation-verifier", "manuscript-reviewer",
})

TEST_DOMAIN = "quality"


def writes_tests(spec: AgentSpec) -> bool:
    """Test-writing roles, derived from the registry rather than a hand-kept list."""
    return (spec.phase == Phase.VERIFY and spec.domain == TEST_DOMAIN
            and spec.agent_id not in NON_CODE_ROLES)


def test_ownership(spec: AgentSpec, writers: list[str]) -> str:
    """Who writes the tests in this run, from ``spec``'s point of view.

    Agent review (item 4): the standard told build agents to write tests while the
    unit-testing agent wrote them too, inviting duplicate tests and edit conflicts.
    ``writers`` are the names of the test-writing agents in the run.
    """
    if spec.phase not in EDIT_PHASES or spec.agent_id in NON_CODE_ROLES:
        return ""
    if writes_tests(spec):
        return ("Tests: you own the tests for this change; cover the behaviour, edge cases "
                "and error paths the build agents list in their handover.")
    named = ", ".join(writers)
    verb = "writes" if len(writers) == 1 else "write"
    if spec.phase == Phase.BUILD:
        if writers:
            return (f"Tests: {named} {verb} the tests in this run. Do not add tests "
                    "yourself; make the code testable and list in handover the behaviour, "
                    "edge cases and error paths to cover.")
        return ("Tests: no testing agent is in this run, so write the tests yourself for "
                "new behaviour, edge cases and error paths.")
    if writers:
        return (f"Tests: {named} {verb} the tests in this run; report missing tests as "
                "findings instead of writing them.")
    return ""


# Checked by the verifier on every code change. Grouped so the review stays short:
# readability and consistency, robustness and security, then completeness.
QUALITY_GATE_CRITERIA: tuple[str, ...] = (
    "Code quality: the changed code follows the project's existing conventions and "
    "structure, with meaningful names, focused functions, no duplicated logic and no "
    "unnecessary abstraction.",
    "Robustness: errors are handled explicitly (none swallowed), input is validated at "
    "boundaries, and no secrets, paths or settings are hard-coded.",
    "Completeness: no placeholder, stub or debug code remains, and new behaviour has "
    "tests covering edge and error cases.",
)
