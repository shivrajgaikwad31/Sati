"""Provider-neutral request/response contract shared by every model backend.

Both the Claude API backend (``claude.py``) and the Claude Code plan backend
(``claude_code.py``) use the same analyzer prompt, JSON schemas and parsing,
so agent behaviour is identical whichever way the model is reached.
"""

from __future__ import annotations

from typing import Any

from sati.analyzer import AnalysisError, apply_selection_policy, tokenize
from sati.intent import Intent, classify_intent
from sati.models import (MASTER_ONLY_ACTIONS, SEVERITIES, Complexity, CriterionResult,
                         ExecutionResult, Finding, Selection, SensitiveAction, TaskAnalysis)
from sati.registry import AgentRegistry
from sati.remits import REMITS

ANALYZER_INSTRUCTIONS = (
    "You are the Master Orchestrator of a software engineering platform. "
    "From the registered agents below, select only the agents this request "
    "truly needs - no agent just because it is available. Prefer one generalist "
    "over several overlapping framework specialists. Give a one-line reason each.\n\n"
    "Registered agents (id | domain | phase | description):\n"
)

PLACEHOLDER_DELIVERABLES = frozenset({"see summary", "see above", "see below", "n/a", "na",
                                      "none", "tbd", "todo", "..."})

EXECUTOR_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "deliverable": {"type": "string"},
        "status": {"type": "string", "enum": ["completed", "blocked"]},
        "sensitive_actions": {
            "type": "array",
            # Budget overruns and execution-config checks are raised by the Master only.
            "items": {"type": "string", "enum": [
                a.value for a in SensitiveAction if a not in MASTER_ONLY_ACTIONS]},
        },
        "additional_expertise": {"type": "array", "items": {"type": "string"}},
        # Round-3: structured handover and acceptance checking.
        "handover": {"type": "string"},
        "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
        "criteria_results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"criterion": {"type": "string"}, "met": {"type": "boolean"},
                               "evidence": {"type": "string"}},
                "required": ["criterion", "met", "evidence"],
                "additionalProperties": False,
            },
        },
        # Defects the agent found; critical/high ones in changed files get a fix round.
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"severity": {"type": "string", "enum": list(SEVERITIES)},
                               "file": {"type": "string"}, "line": {"type": "integer"},
                               "issue": {"type": "string"}, "fix": {"type": "string"}},
                "required": ["severity", "file", "line", "issue", "fix"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "deliverable", "status", "sensitive_actions", "additional_expertise",
                 "handover", "acceptance_criteria", "criteria_results", "findings"],
    "additionalProperties": False,
}


def _what_it_does(agent_id: str) -> str:
    """First sentence of an agent's own remit: what it does, beyond its keywords.

    Agent review (item 8): the analyzer chose between agents by their trigger words
    alone. Domain defaults are left out: they are the same for a whole domain.
    """
    remit = REMITS.get(agent_id, "")
    first = remit.split(". ", 1)[0].rstrip(".")
    return f" | does: {first}" if first else ""


def analyzer_system_prompt(registry: AgentRegistry) -> str:
    catalog = "\n".join(f"{s.agent_id} | {s.domain} | {s.phase.name} | {s.description}"
                        f"{_what_it_does(s.agent_id)}" for s in registry.all())
    return ANALYZER_INSTRUCTIONS + catalog


def analysis_schema(registry: AgentRegistry) -> dict[str, Any]:
    ids = [s.agent_id for s in registry.all()]
    return {
        "type": "object",
        "properties": {
            "objective": {"type": "string"},
            "complexity": {"type": "string", "enum": [c.value for c in Complexity]},
            "technologies": {"type": "array", "items": {"type": "string"}},
            "is_new_application": {"type": "boolean"},
            "intent": {"type": "string", "enum": [i.value for i in Intent]},
            "selections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "agent_id": {"type": "string", "enum": ids},
                        "reason": {"type": "string"},
                    },
                    "required": ["agent_id", "reason"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["objective", "complexity", "technologies",
                     "is_new_application", "intent", "selections"],
        "additionalProperties": False,
    }


def parse_analysis(registry: AgentRegistry, request: str, data: dict[str, Any],
                   analyzer: str) -> TaskAnalysis:
    """Validate model output, keep only registered agents, apply Master policy."""
    try:
        raw = [Selection(s["agent_id"], s["reason"]) for s in data["selections"]
               if s["agent_id"] in registry]
        # Older outputs without an intent fall back to the deterministic rules.
        intent = Intent(data["intent"]) if "intent" in data else classify_intent(request)
        new_app = intent == Intent.CHANGE and (
            bool(data["is_new_application"]) or "new-app" in tokenize(request))
        objective, technologies = str(data["objective"]), tuple(data["technologies"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AnalysisError(f"analysis output did not match the schema ({exc!r})") from exc
    selections, complexity = apply_selection_policy(registry, raw, new_app=new_app,
                                                    intent=intent, request=request)
    return TaskAnalysis(objective=objective, complexity=complexity, technologies=technologies,
                        selections=selections, analyzer=analyzer, intent=intent)


def _is_placeholder(deliverable: str) -> bool:
    normalised = deliverable.strip().lower().rstrip(".!")
    return not normalised or normalised in PLACEHOLDER_DELIVERABLES


def parse_result(data: dict[str, Any], usage: dict[str, int]) -> ExecutionResult:
    """Map validated agent output to an ExecutionResult (raises KeyError/ValueError).

    A completed result whose deliverable is empty or only points elsewhere raises
    ValueError, so the executor reports a failure and the retry climbs a model rank
    (audit finding: haiku returned "See summary." after its structured output failed).
    """
    if data["status"] == "completed" and _is_placeholder(data["deliverable"]):
        raise ValueError(f"no deliverable (got {data['deliverable']!r})")
    return ExecutionResult(
        summary=data["summary"],
        deliverable=data["deliverable"],
        blocked=data["status"] == "blocked",
        sensitive_actions=tuple(SensitiveAction(a) for a in data["sensitive_actions"]),
        additional_expertise=tuple(data["additional_expertise"]),
        handover=str(data.get("handover") or ""),
        acceptance_criteria=tuple(str(c) for c in data.get("acceptance_criteria") or ()
                                  if str(c).strip()),
        criteria_results=tuple(
            CriterionResult(str(r["criterion"]), bool(r["met"]), str(r.get("evidence", "")))
            for r in data.get("criteria_results") or ()),
        findings=tuple(_parse_finding(f) for f in data.get("findings") or ()),
        **usage,
    )


def _parse_finding(data: dict[str, Any]) -> Finding:
    severity = str(data["severity"]).lower()
    if severity not in SEVERITIES:
        raise ValueError(f"unknown finding severity {data['severity']!r}")
    return Finding(severity=severity, file=str(data["file"]), line=int(data.get("line") or 0),
                   issue=str(data["issue"]), fix=str(data.get("fix") or ""))
