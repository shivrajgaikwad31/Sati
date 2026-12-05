"""Run outcome in machine-readable form: the run record and what /sati reads."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime

from sati.models import AgentRun, OrchestrationReport
from sati.usage import usage_rows


def report_status(report: OrchestrationReport) -> str:
    if report.succeeded:
        return "SUCCESS"
    if report.paused:
        return "PAUSED"
    if report.pending_approvals:
        return "NEEDS_APPROVAL"
    return "INCOMPLETE"


def _superseded_row(run: AgentRun) -> dict:
    result = run.result
    return {"agent_id": run.agent_id, "state": run.state.value, "attempts": run.attempts,
            "summary": result.summary if result else (run.error or ""),
            "unmet_criteria": [c.criterion for c in result.criteria_results if not c.met]
            if result else [],
            "findings": [f.describe() for f in result.findings] if result else []}


def report_summary(report: OrchestrationReport) -> dict:
    return {
        "run_id": report.run_id, "request": report.request, "status": report_status(report),
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "intent": report.plan.analysis.intent.value,
        "complexity": report.plan.analysis.complexity.value,
        "agents": {r.agent_id: {"state": r.state.value, "attempts": r.attempts,
                                "summary": r.result.summary if r.result else (r.error or "")}
                   for r in report.runs},
        "files_changed": list(report.files_changed),
        "tests": [{"command": t.command, "passed": t.passed, "exit_code": t.exit_code}
                  for t in report.test_runs],
        "criteria": list(report.criteria), "unmet_criteria": list(report.unmet_criteria),
        "open_findings": list(report.open_findings),
        "usage": usage_rows(report),
        "turns": [asdict(t) for t in report.turn_samples],
        "unmatched_expertise": list(report.unmatched_expertise),
        "superseded": [_superseded_row(r) for r in report.superseded],
        "escalations": list(report.escalations),
        "pending_approvals": [{"agent_id": a, "action": act}
                              for a, act in report.pending_approvals],
        "paused": report.paused,
        "tokens": {"input": report.total_input_tokens, "output": report.total_output_tokens},
    }
