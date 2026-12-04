"""Run outcome in machine-readable form: the run record and what /sati reads."""

from __future__ import annotations

from datetime import datetime

from sati.models import OrchestrationReport
from sati.usage import usage_rows


def report_status(report: OrchestrationReport) -> str:
    if report.succeeded:
        return "SUCCESS"
    if report.paused:
        return "PAUSED"
    if report.pending_approvals:
        return "NEEDS_APPROVAL"
    return "INCOMPLETE"


def report_summary(report: OrchestrationReport) -> dict:
    return {
        "run_id": report.run_id, "request": report.request, "status": report_status(report),
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "intent": report.plan.analysis.intent.value,
        "agents": {r.agent_id: {"state": r.state.value, "attempts": r.attempts,
                                "summary": r.result.summary if r.result else (r.error or "")}
                   for r in report.runs},
        "files_changed": list(report.files_changed),
        "tests": [{"command": t.command, "passed": t.passed, "exit_code": t.exit_code}
                  for t in report.test_runs],
        "criteria": list(report.criteria), "unmet_criteria": list(report.unmet_criteria),
        "open_findings": list(report.open_findings),
        "usage": usage_rows(report),
        "unmatched_expertise": list(report.unmatched_expertise),
        "escalations": list(report.escalations),
        "pending_approvals": [{"agent_id": a, "action": act}
                              for a, act in report.pending_approvals],
        "paused": report.paused,
        "tokens": {"input": report.total_input_tokens, "output": report.total_output_tokens},
    }
