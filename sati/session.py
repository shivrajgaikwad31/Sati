"""The Master Orchestrator's bookkeeping for one request, and its checkpoint form.

Round-3 review: run state lived only in memory, so an interrupted run (a crash,
a closed terminal, a usage limit) lost track of which stages had finished. The
session now round-trips through JSON, so ``sati resume`` can continue it.

File changes are not stored: approved ones are already applied to the project,
and ``files_changed`` records which.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

from sati.intent import Intent
from sati.models import (ActivationPlan, AgentRun, AgentSpec, AgentState, Complexity,
                         CriterionResult, ExecutionResult, Finding, Phase, Selection,
                         SensitiveAction, Stage, TaskAnalysis, TurnSample)
from sati.registry import AgentRegistry
from sati.testing import TestRun

CHECKPOINT_FORMAT = 1
# Stops caused by a run's own limits; a resumed run (fresh budget, clock and call
# count) runs those agents again.
DEADLINE_STOP = "run deadline reached"
RESUMABLE_STOPS = (DEADLINE_STOP, "token budget exhausted", "model call limit reached",
                   "token budget kept for essential checks")


@dataclass
class RunSession:
    """Mutable bookkeeping for one request, private to the orchestrator."""

    request: str
    plan: ActivationPlan
    run_id: str = ""
    tokens: frozenset[str] = frozenset()
    runs: dict[str, AgentRun] = field(default_factory=dict)
    events: list[str] = field(default_factory=list)
    pending: list[Stage] = field(default_factory=list)
    executed: list[Stage] = field(default_factory=list)
    added: list[Selection] = field(default_factory=list)
    prepared: dict[str, Any] = field(default_factory=dict)  # not checkpointed
    completed: list[tuple[AgentSpec, ExecutionResult]] = field(default_factory=list)
    last_errors: dict[str, str] = field(default_factory=dict)
    escalations: list[str] = field(default_factory=list)
    notes: list[tuple[str, str]] = field(default_factory=list)  # Master findings for agents
    files_changed: list[str] = field(default_factory=list)
    test_runs: list[TestRun] = field(default_factory=list)
    tested_changes: int = 0
    remediation_rounds: int = 0
    awaiting_retest: bool = False
    # Retries that are not the model's fault (edit conflicts, timeouts) keep the tier.
    same_tier_retries: dict[str, int] = field(default_factory=dict)
    read_only: set[str] = field(default_factory=set)  # agents that may not edit
    undelivered: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    criteria: list[str] = field(default_factory=list)
    unmet_criteria: list[str] = field(default_factory=list)
    # agent id -> its critical/high findings in changed files still awaiting a fix
    open_findings: dict[str, list[str]] = field(default_factory=dict)
    lessons_shown: set[str] = field(default_factory=set)  # names, for lesson stats
    applied_by: dict[str, int] = field(default_factory=dict)  # agent -> files applied
    unmatched_expertise: list[str] = field(default_factory=list)
    superseded: list[AgentRun] = field(default_factory=list)  # earlier, replaced attempts
    turn_samples: list[TurnSample] = field(default_factory=list)  # one per agent session
    fallbacks_used: set[str] = field(default_factory=set)  # agents already replaced once
    paused: str = ""
    sources: list[str] = field(default_factory=list)  # protected originals (--source)
    current: Stage | None = None  # the stage being executed, for checkpoints


# ------------------------------------------------------------- encoding
def encode_result(result: ExecutionResult) -> dict[str, Any]:
    data = asdict(replace(result, changes=()))
    data["sensitive_actions"] = [a.value for a in result.sensitive_actions]
    return data


def decode_result(data: dict[str, Any]) -> ExecutionResult:
    return ExecutionResult(
        summary=data["summary"], deliverable=data["deliverable"], blocked=data["blocked"],
        sensitive_actions=tuple(SensitiveAction(a) for a in data["sensitive_actions"]),
        additional_expertise=tuple(data["additional_expertise"]),
        input_tokens=data.get("input_tokens", 0), output_tokens=data.get("output_tokens", 0),
        cache_read_tokens=data.get("cache_read_tokens", 0),
        cache_write_tokens=data.get("cache_write_tokens", 0),
        from_cache=data.get("from_cache", False),
        workspace_notes=tuple(data.get("workspace_notes", ())),
        handover=data.get("handover", ""),
        acceptance_criteria=tuple(data.get("acceptance_criteria", ())),
        criteria_results=tuple(CriterionResult(**r) for r in data.get("criteria_results", ())),
        findings=tuple(Finding(**f) for f in data.get("findings", ())),
        turns=data.get("turns", 0),
    )


def _encode_stage(stage: Stage) -> dict[str, Any]:
    return {"phase": stage.phase.value, "agents": list(stage.agent_ids)}


def _decode_stage(data: dict[str, Any]) -> Stage:
    return Stage(Phase(data["phase"]), tuple(data["agents"]))


def _encode_run(run: AgentRun) -> dict[str, Any]:
    return {"agent_id": run.agent_id, "state": run.state.value, "attempts": run.attempts,
            "error": run.error, "history": [s.value for s in run.history],
            "result": encode_result(run.result) if run.result else None}


def _decode_run(data: dict[str, Any]) -> AgentRun:
    return AgentRun(data["agent_id"], AgentState(data["state"]), data["attempts"],
                    decode_result(data["result"]) if data["result"] else None, data["error"],
                    tuple(AgentState(s) for s in data["history"]))


def encode_analysis(a: TaskAnalysis) -> dict[str, Any]:
    return {"objective": a.objective, "complexity": a.complexity.value,
            "technologies": list(a.technologies), "analyzer": a.analyzer,
            "notes": list(a.notes), "intent": a.intent.value,
            "selections": [[s.agent_id, s.reason] for s in a.selections]}


def decode_analysis(data: dict[str, Any]) -> TaskAnalysis:
    return TaskAnalysis(objective=data["objective"], complexity=Complexity(data["complexity"]),
                        technologies=tuple(data["technologies"]),
                        selections=tuple(Selection(a, r) for a, r in data["selections"]),
                        analyzer=data["analyzer"], notes=tuple(data["notes"]),
                        intent=Intent(data.get("intent", Intent.CHANGE.value)))


def encode_session(s: RunSession) -> dict[str, Any]:
    """JSON-safe checkpoint of everything needed to continue the run."""
    in_progress = [s.current] if s.current is not None else []
    return {
        "format": CHECKPOINT_FORMAT, "run_id": s.run_id, "request": s.request,
        "plan": {"analysis": encode_analysis(s.plan.analysis),
                 "stages": [_encode_stage(st) for st in s.plan.stages],
                 "not_required_count": s.plan.not_required_count},
        "runs": [_encode_run(r) for r in s.runs.values()],
        "events": s.events,
        # The stage in progress is re-run for its unfinished agents on resume.
        "pending": [_encode_stage(st) for st in in_progress + s.pending],
        "executed": [_encode_stage(st) for st in s.executed],
        "added": [[sel.agent_id, sel.reason] for sel in s.added],
        "completed": [spec.agent_id for spec, _ in s.completed],
        "last_errors": s.last_errors, "escalations": s.escalations,
        "notes": [list(n) for n in s.notes], "files_changed": s.files_changed,
        "test_runs": [asdict(t) for t in s.test_runs], "tested_changes": s.tested_changes,
        "remediation_rounds": s.remediation_rounds, "awaiting_retest": s.awaiting_retest,
        "same_tier_retries": s.same_tier_retries, "read_only": sorted(s.read_only),
        "undelivered": s.undelivered, "input_tokens": s.input_tokens,
        "output_tokens": s.output_tokens, "criteria": s.criteria,
        "unmet_criteria": s.unmet_criteria, "open_findings": s.open_findings,
        "lessons_shown": sorted(s.lessons_shown), "applied_by": s.applied_by,
        "unmatched_expertise": s.unmatched_expertise,
        "superseded": [_encode_run(r) for r in s.superseded],
        "turn_samples": [asdict(t) for t in s.turn_samples],
        "fallbacks_used": sorted(s.fallbacks_used),
        "paused": s.paused, "sources": s.sources,
    }


def decode_session(data: dict[str, Any], registry: AgentRegistry) -> RunSession:
    if data.get("format") != CHECKPOINT_FORMAT:
        raise ValueError(f"unsupported checkpoint format: {data.get('format')!r}")
    plan_data = data["plan"]
    plan = ActivationPlan(decode_analysis(plan_data["analysis"]),
                          tuple(_decode_stage(st) for st in plan_data["stages"]),
                          plan_data["not_required_count"])
    runs = {r["agent_id"]: _decode_run(r) for r in data["runs"]}
    completed = [(registry.get(a), runs[a].result) for a in data["completed"]
                 if a in runs and runs[a].result is not None]
    return RunSession(
        request=data["request"], plan=plan, run_id=data["run_id"], runs=runs,
        events=list(data["events"]),
        pending=[_decode_stage(st) for st in data["pending"]],
        executed=[_decode_stage(st) for st in data["executed"]],
        added=[Selection(a, r) for a, r in data["added"]], completed=completed,
        last_errors=dict(data["last_errors"]), escalations=list(data["escalations"]),
        notes=[(a, b) for a, b in data["notes"]], files_changed=list(data["files_changed"]),
        test_runs=[TestRun(**t) for t in data["test_runs"]],
        tested_changes=data["tested_changes"], remediation_rounds=data["remediation_rounds"],
        awaiting_retest=data["awaiting_retest"],
        same_tier_retries=dict(data["same_tier_retries"]), read_only=set(data["read_only"]),
        undelivered=data["undelivered"], input_tokens=data["input_tokens"],
        output_tokens=data["output_tokens"], criteria=list(data["criteria"]),
        unmet_criteria=list(data["unmet_criteria"]),
        open_findings={a: list(f) for a, f in data.get("open_findings", {}).items()},
        lessons_shown=set(data.get("lessons_shown", ())),
        applied_by=dict(data.get("applied_by", {})),
        unmatched_expertise=list(data.get("unmatched_expertise", ())),
        superseded=[_decode_run(r) for r in data.get("superseded", ())],
        turn_samples=[TurnSample(**t) for t in data.get("turn_samples", ())],
        fallbacks_used=set(data["fallbacks_used"]), paused=data["paused"],
        sources=list(data.get("sources", ())),  # absent in checkpoints before academic plans
    )


# ------------------------------------------------------------ resume rules
def needs_rerun(run: AgentRun, approved: frozenset[SensitiveAction]) -> bool:
    """Whether ``sati resume`` runs this agent again."""
    if run.state == AgentState.COMPLETED:
        return False
    if run.state != AgentState.STOPPED:
        return True  # interrupted, paused or failed mid-run
    error = run.error or ""
    if any(reason in error for reason in RESUMABLE_STOPS):
        return True  # stopped by this run's limits, not by the agent's own work
    if "denied" not in error:
        return False
    return any(a.value in error for a in approved) or (
        SensitiveAction.BUDGET_OVERRUN in approved and "overrun denied" in error)


def held_for_approval(session: RunSession) -> list[str]:
    """Agents stopped only because a human has not approved them yet."""
    return [a for a, r in session.runs.items()
            if r.state == AgentState.STOPPED and "approval denied" in (r.error or "")]
