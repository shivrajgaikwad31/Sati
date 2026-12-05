"""Agent prompt construction, shared by real executors, estimators and the cache.

The specialist system prompt carries the agent's remit, the code quality
standard for agents that can write code, and an output-discipline rule.
"""

from __future__ import annotations

import platform

from sati.executors import AgentTask
from sati.models import EDIT_PHASES, AgentSpec, Phase
from sati.remits import remit_for
from sati.standards import CODE_QUALITY_STANDARD, NON_CODE_ROLES

# Bump when prompt wording changes: it is part of every cache key.
# 5: remits, handover, acceptance criteria, read-only wording (round 3).
# 6: code quality standard for every code-writing agent (section 16).
# 7: report and documentation roles no longer get the code quality standard.
# 8: VERIFY and RELEASE agents see the files changed earlier in the run.
# 9: defects are reported as structured findings; cited evidence is checked; agents
#    are told they cannot run tests and which agent owns the tests in the run; every
#    agent without its own remit gets its domain's default remit; approved lessons
#    are shown up front.
# 10: the verifier must cite at least one file for every criterion.
# 11: academic roles; changing a research finding is a sensitive action.
# 12: the manuscript reviewer is told to be concise and to recompute statistics.
PROMPT_VERSION = "12"

# Live runs 20261204-121023-8b40 and -121843-71c3: the quality-gate criteria came back
# with no file cited in both runs, so their evidence could not be checked.
CRITERIA_HEADING = (
    "Acceptance criteria to verify. Report each in criteria_results; its evidence must "
    "name at least one file, and the function or test where relevant. This includes the "
    "code quality, robustness and completeness criteria: cite the file you judged.")

CHANGED_FILES_HEADING = ("Files changed in this run (verified by the Master; read these "
                         "before judging the work):")
LESSONS_HEADING = "Known pitfalls in this project (approved lessons from earlier runs):"
# Keeps the prompt bounded on large changes; the agent can still search the rest.
MAX_LISTED_CHANGED_FILES = 40

# wf2 live rerun 2: generated tests left SQLite connections open, which only fails on
# Windows (an open file cannot be deleted). Agents now know where the tests run.
RUNTIME = (
    f"Runtime: {platform.system()} {platform.release()}, Python "
    f"{platform.python_version()}. The Master runs the tests here, so code and tests "
    "must work on it: close files and database connections (use context managers) "
    "before deleting them or their temporary directories."
)

PERMISSIONS = {
    Phase.DISCOVERY: "Read-only: read and search files; do not edit anything.",
    Phase.DESIGN: "Read-only: read and search files; do not edit anything.",
    Phase.BUILD: "May edit and create source files for this task. Do not delete files.",
    Phase.VERIFY: "May add or update tests. Do not change production code; report "
                  "defects instead. The Master Orchestrator runs the test suite.",
    Phase.RELEASE: "May edit build, CI and deployment configuration. Never deploy, "
                   "publish or push.",
}

# Audit finding: read-only agents reported "blocked" instead of delivering.
NO_EDIT_FALLBACK = (
    "If file editing is not available to you in this session, do not report blocked: "
    "put the complete code, tests or specification in your deliverable instead."
)

CONCISE_OUTPUT_RULE = (
    "Keep summary under 80 words: report only findings, decisions, changes and "
    "unresolved issues. Put the work itself in deliverable. Do not restate the "
    "upstream work you were given. In handover (max 120 words) give the next "
    "specialist what it needs: decisions, interfaces, files touched and open issues. "
    "Leave acceptance_criteria and criteria_results empty unless your remit asks for them. "
    "Report each defect you find in findings (severity critical, high, medium or low; "
    "the file; the line, or 0; the issue; the fix); leave it empty if you found none. "
    "The Master fixes critical and high findings in changed files before the run can pass."
)
READ_ONLY_PERMISSION = "Read-only: read and search files; do not edit anything."


def agent_system_prompt(spec: AgentSpec) -> str:
    remit = remit_for(spec)
    standards = f" Working standards: {remit}" if remit else ""
    if spec.phase in EDIT_PHASES and spec.agent_id not in NON_CODE_ROLES:
        standards += f" {CODE_QUALITY_STANDARD}"
    return (
        f"You are the {spec.name}, one specialist in a team coordinated by a Master "
        f"Orchestrator. Your remit: {spec.description}.{standards} Do only your part. "
        "Do not perform work belonging to other specialists. If your work would change "
        "the architecture, delete files, run destructive database operations, contact "
        "external parties, move money, deploy to production, make a security "
        "decision or change a research finding, method, number or conclusion, list it "
        "in sensitive_actions; a human approves those. If you need "
        "expertise outside your remit, name it in additional_expertise instead of "
        "doing it yourself. Use status 'blocked' only when you cannot proceed. "
        + CONCISE_OUTPUT_RULE
    )


def permissions_for(task: AgentTask) -> str:
    if task.read_only:
        return READ_ONLY_PERMISSION + " Put findings and proposed changes in your deliverable."
    if task.spec.phase in (Phase.DISCOVERY, Phase.DESIGN):
        # Round-3 live run: the "put the code in your deliverable" fallback made the
        # requirements analyst write the implementation too. Read-only roles don't.
        return PERMISSIONS[task.spec.phase]
    return f"{PERMISSIONS[task.spec.phase]} {NO_EDIT_FALLBACK}"


def _changed_files_section(paths: tuple[str, ...]) -> str:
    listed = [f"- {path}" for path in paths[:MAX_LISTED_CHANGED_FILES]]
    hidden = len(paths) - len(listed)
    if hidden > 0:
        listed.append(f"- ... and {hidden} more")
    return CHANGED_FILES_HEADING + "\n" + "\n".join(listed)


def agent_user_prompt(task: AgentTask) -> str:
    upstream = "\n".join(f"- {name}: {digest}" for name, digest in task.upstream) or "- none yet"
    parts = [
        f"User request: {task.request}",
        f"Objective: {task.objective}",
        f"Technologies: {', '.join(task.technologies) or 'unspecified'}",
        f"Permissions: {permissions_for(task)}",
        RUNTIME,
    ]
    if task.test_ownership:
        parts.append(task.test_ownership)
    if task.criteria:
        parts.append(CRITERIA_HEADING + "\n"
                     + "\n".join(f"{n}. {c}" for n, c in enumerate(task.criteria, start=1)))
    if task.lessons:
        parts.append(LESSONS_HEADING + "\n" + "\n".join(f"- {a}" for a in task.lessons))
    if task.decisions:
        parts.append("Recorded project decisions:\n" + "\n".join(f"- {d}" for d in task.decisions))
    parts.append(f"Work already completed by other agents:\n{upstream}")
    if task.changed_files:
        parts.append(_changed_files_section(task.changed_files))
    if task.files:
        parts.append("Relevant project files (excerpts):\n" + "\n\n".join(
            f"--- {path}\n{snippet}" for path, snippet in task.files))
    return "\n".join(parts)
