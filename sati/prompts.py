"""Agent prompt construction, shared by real executors, estimators and the cache.

The specialist system prompt is unchanged from the original executor; the only
addition is a short output-discipline rule so findings stay concise.
"""

from __future__ import annotations

import platform

from sati.executors import AgentTask
from sati.models import AgentSpec, Phase

# Bump when prompt wording changes: it is part of every cache key.
PROMPT_VERSION = "4"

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
    "upstream work you were given."
)


def agent_system_prompt(spec: AgentSpec) -> str:
    return (
        f"You are the {spec.name}, one specialist in a team coordinated by a Master "
        f"Orchestrator. Your remit: {spec.description}. Do only your part. Do not "
        "perform work belonging to other specialists. If your work would change the "
        "architecture, delete files, run destructive database operations, contact "
        "external parties, move money, deploy to production or make a security "
        "decision, list it in sensitive_actions; a human approves those. If you need "
        "expertise outside your remit, name it in additional_expertise instead of "
        "doing it yourself. Use status 'blocked' only when you cannot proceed. "
        + CONCISE_OUTPUT_RULE
    )


def agent_user_prompt(task: AgentTask) -> str:
    upstream = "\n".join(f"- {name}: {digest}" for name, digest in task.upstream) or "- none yet"
    parts = [
        f"User request: {task.request}",
        f"Objective: {task.objective}",
        f"Technologies: {', '.join(task.technologies) or 'unspecified'}",
        f"Permissions: {PERMISSIONS[task.spec.phase]} {NO_EDIT_FALLBACK}",
        RUNTIME,
    ]
    if task.decisions:
        parts.append("Recorded project decisions:\n" + "\n".join(f"- {d}" for d in task.decisions))
    parts.append(f"Work already completed by other agents:\n{upstream}")
    if task.files:
        parts.append("Relevant project files (excerpts):\n" + "\n\n".join(
            f"--- {path}\n{snippet}" for path, snippet in task.files))
    return "\n".join(parts)
