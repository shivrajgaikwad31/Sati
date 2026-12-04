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
PROMPT_VERSION = "7"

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
    "Leave acceptance_criteria and criteria_results empty unless your remit asks for them."
)
READ_ONLY_PERMISSION = "Read-only: read and search files; do not edit anything."


def agent_system_prompt(spec: AgentSpec) -> str:
    remit = remit_for(spec.agent_id)
    standards = f" Working standards: {remit}" if remit else ""
    if spec.phase in EDIT_PHASES and spec.agent_id not in NON_CODE_ROLES:
        standards += f" {CODE_QUALITY_STANDARD}"
    return (
        f"You are the {spec.name}, one specialist in a team coordinated by a Master "
        f"Orchestrator. Your remit: {spec.description}.{standards} Do only your part. "
        "Do not perform work belonging to other specialists. If your work would change "
        "the architecture, delete files, run destructive database operations, contact "
        "external parties, move money, deploy to production or make a security "
        "decision, list it in sensitive_actions; a human approves those. If you need "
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


def agent_user_prompt(task: AgentTask) -> str:
    upstream = "\n".join(f"- {name}: {digest}" for name, digest in task.upstream) or "- none yet"
    parts = [
        f"User request: {task.request}",
        f"Objective: {task.objective}",
        f"Technologies: {', '.join(task.technologies) or 'unspecified'}",
        f"Permissions: {permissions_for(task)}",
        RUNTIME,
    ]
    if task.criteria:
        parts.append("Acceptance criteria to verify (report each in criteria_results):\n"
                     + "\n".join(f"{n}. {c}" for n, c in enumerate(task.criteria, start=1)))
    if task.decisions:
        parts.append("Recorded project decisions:\n" + "\n".join(f"- {d}" for d in task.decisions))
    parts.append(f"Work already completed by other agents:\n{upstream}")
    if task.files:
        parts.append("Relevant project files (excerpts):\n" + "\n\n".join(
            f"--- {path}\n{snippet}" for path, snippet in task.files))
    return "\n".join(parts)
