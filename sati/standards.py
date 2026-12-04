"""Engineering standard for every agent that writes code, and the gate that enforces it.

Section 16 of the programme brief: code from any Sati agent must read like the
work of an experienced engineer, and the Master must treat that as an acceptance
criterion. Remits (``sati.remits``) only cover a few dozen agents, so the
standard is given to every agent in a phase that can edit code, and the quality
gate goes to the verifier with the acceptance criteria. An unmet gate criterion
goes through the same fix-and-re-check round as any other unmet criterion.
"""

from __future__ import annotations

CODE_QUALITY_STANDARD = (
    "Code quality standard: read the surrounding code first and follow its conventions, "
    "layout and style; reuse what exists instead of duplicating it. Make the smallest change "
    "that meets the request. Use names that say what a thing holds or does, keep functions "
    "focused and nesting shallow, and add an abstraction only when a second use needs it. "
    "Validate input at boundaries; handle errors explicitly and never swallow them. No "
    "hard-coded secrets, paths or settings. Comment only what the code cannot say. No "
    "placeholder or fake implementations, no unused code or debug output. Cover new "
    "behaviour, edge cases and error paths with tests. Never claim tests pass unless you ran "
    "them and read the result."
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
})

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
