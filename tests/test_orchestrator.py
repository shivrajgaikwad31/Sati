"""Integration tests for the MasterOrchestrator and the CLI."""

from types import SimpleNamespace

import pytest

from sati import claude as claude_mod
from sati.analyzer import AnalysisError, HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.cli import main
from sati.executors import DryRunExecutor, ExecutionError
from sati.lifecycle import ALLOWED_TRANSITIONS
from sati.models import AgentState, ExecutionResult, OperatingMode, SensitiveAction
from sati.orchestrator import MasterOrchestrator
from sati.registry import AgentRegistry
from sati.resources import ResourceManager

S = AgentState
AUTH_REQUEST = "Add Google authentication to my existing React and FastAPI application."


class ApproveAll:
    def __init__(self):
        self.asked = []

    def approve(self, agent_id, action, context):
        self.asked.append((agent_id, action))
        return True


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


def make(registry, script=None, mode=OperatingMode.REVIEW, approver=None, **kw):
    return MasterOrchestrator(
        registry, HeuristicAnalyzer(registry), DryRunExecutor(script),
        ApprovalGate(mode, approver or DenyAllApprover()), kw.pop("resources", None), **kw)


def assert_legal_histories(report):
    for run in report.runs:
        assert run.history[0] == S.INACTIVE
        for a, b in zip(run.history, run.history[1:]):
            assert b in ALLOWED_TRANSITIONS[a], (run.agent_id, a, b)


def test_full_run_completes_only_selected_agents(registry):
    report = make(registry).run(AUTH_REQUEST)
    assert report.succeeded
    assert len(report.runs) == 9 and report.plan.not_required_count == 193
    assert_legal_histories(report)


def test_later_stages_receive_upstream_output(registry):
    seen = {}

    def capture(task):
        seen["upstream"] = [name for name, _ in task.upstream]
        return ExecutionResult("reviewed", "ok")

    make(registry, {"code-review-agent": capture}).run(AUTH_REQUEST)
    assert "Software Architect" in seen["upstream"]
    assert "Backend Developer" in seen["upstream"]


def test_failed_agent_is_retried_then_succeeds(registry):
    calls = {"n": 0}

    def flaky(task):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ExecutionError("transient")
        return ExecutionResult("done", "ok")

    report = make(registry, {"backend-developer": flaky}).run(AUTH_REQUEST)
    run = next(r for r in report.runs if r.agent_id == "backend-developer")
    assert run.state == S.COMPLETED and run.attempts == 2
    assert S.FAILED in run.history
    assert_legal_histories(report)


def test_agent_failing_every_attempt_is_stopped(registry):
    def broken(task):
        raise ExecutionError("always")

    report = make(registry, {"backend-developer": broken}).run(AUTH_REQUEST)
    run = next(r for r in report.runs if r.agent_id == "backend-developer")
    assert run.state == S.STOPPED and run.attempts == 2 and not report.succeeded


@pytest.mark.parametrize("result", [
    ExecutionResult("cannot continue", "x", blocked=True),
    ExecutionResult("", ""),
])
def test_invalid_output_fails_validation(registry, result):
    report = make(registry, {"frontend-developer": result}, max_attempts=1).run(AUTH_REQUEST)
    run = next(r for r in report.runs if r.agent_id == "frontend-developer")
    assert run.state == S.STOPPED and S.REVIEW in run.history


def test_sensitive_output_needs_human_approval(registry):
    risky = ExecutionResult("drop table", "sql", sensitive_actions=(
        SensitiveAction.DESTRUCTIVE_DB_OPERATION,))
    denied = make(registry, {"backend-developer": risky}).run(AUTH_REQUEST)
    run = next(r for r in denied.runs if r.agent_id == "backend-developer")
    assert run.state == S.STOPPED and "denied" in run.error

    approver = ApproveAll()
    allowed = make(registry, {"backend-developer": risky}, approver=approver).run(AUTH_REQUEST)
    assert allowed.succeeded
    assert approver.asked == [("backend-developer", SensitiveAction.DESTRUCTIVE_DB_OPERATION)]


def test_sensitive_agent_is_gated_before_activation(registry):
    report = make(registry).run("Deploy the API to production")
    run = next(r for r in report.runs if r.agent_id == "cloud-deployment-agent")
    assert run.state == S.STOPPED and run.attempts == 0
    # Production deployment is irreversible: AUTO mode still asks, and with no human
    # (DenyAllApprover) it does not run. With a human who approves, it runs.
    auto = make(registry, mode=OperatingMode.AUTO).run("Deploy the API to production")
    run = next(r for r in auto.runs if r.agent_id == "cloud-deployment-agent")
    assert run.state == S.STOPPED and run.attempts == 0
    approver = ApproveAll()
    approved = make(registry, mode=OperatingMode.AUTO, approver=approver).run(
        "Deploy the API to production")
    assert approved.succeeded
    assert ("cloud-deployment-agent", SensitiveAction.PRODUCTION_DEPLOYMENT) in approver.asked


def test_reassessment_activates_requested_specialist(registry):
    needs_migration = ExecutionResult(
        "needs schema change", "ok", additional_expertise=("database migration", "xyzzy"))
    report = make(registry, {"backend-developer": needs_migration},
                  approver=ApproveAll()).run(AUTH_REQUEST)
    run = next(r for r in report.runs if r.agent_id == "data-migration-agent")
    assert run.state == S.COMPLETED
    assert any("no registered agent for 'xyzzy'" in e for e in report.events)
    assert "data-migration-agent" in report.plan.analysis.selected_ids
    assert_legal_histories(report)


def test_reassessment_respects_added_agent_limit(registry):
    asks = ExecutionResult("x", "y", additional_expertise=("docker", "kubernetes"))
    report = make(registry, {"backend-developer": asks}, max_added_agents=1).run(AUTH_REQUEST)
    ids = {r.agent_id for r in report.runs}
    assert "docker-agent" in ids and "kubernetes-agent" not in ids


def test_budget_exhaustion_stops_remaining_agents(registry):
    # The budget fits one call; that call then spends far more than estimated.
    expensive = ExecutionResult("x", "y", input_tokens=500_000, output_tokens=500_000)
    report = make(registry, {"requirements-analyst": expensive},
                  resources=ResourceManager(token_budget=50_000)).run(AUTH_REQUEST)
    states = {r.agent_id: r.state for r in report.runs}
    assert states["requirements-analyst"] == S.COMPLETED
    assert states["code-review-agent"] == S.STOPPED
    assert report.total_input_tokens == 500_000
    assert any('essential check not run' in e for e in report.escalations)


def test_fallback_analyzer_used_when_primary_fails(registry):
    class Broken:
        name = "broken"

        def analyze(self, request):
            raise AnalysisError("offline")

    orch = MasterOrchestrator(registry, Broken(), DryRunExecutor(),
                              ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()),
                              fallback_analyzer=HeuristicAnalyzer(registry))
    plan = orch.plan(AUTH_REQUEST)
    assert plan.analysis.analyzer == "heuristic"
    assert any("broken analyzer failed" in n for n in plan.analysis.notes)

    no_fallback = MasterOrchestrator(registry, Broken(), DryRunExecutor(),
                                     ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()))
    with pytest.raises(AnalysisError):
        no_fallback.plan(AUTH_REQUEST)


# ------------------------------------------------------- Claude integration
def _message(payload, stop_reason="end_turn"):
    import json
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="text", text=json.dumps(payload))],
        usage=SimpleNamespace(input_tokens=11, output_tokens=7),
    )


class FakeStream:
    def __init__(self, message):
        self._m = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._m


class FakeClient:
    def __init__(self, message):
        self.calls = []
        self.messages = SimpleNamespace(create=self._create, stream=self._stream)
        self._m = message

    def _create(self, **kw):
        self.calls.append(kw)
        return self._m

    def _stream(self, **kw):
        self.calls.append(kw)
        return FakeStream(self._m)


def test_claude_analyzer_applies_master_policy(registry):
    client = FakeClient(_message({
        "objective": "add google auth", "complexity": "medium",
        "technologies": ["react"], "is_new_application": False,
        "selections": [{"agent_id": "frontend-developer", "reason": "ui"},
                       {"agent_id": "authentication-authorisation-agent", "reason": "auth"}],
    }))
    analysis = claude_mod.ClaudeAnalyzer(registry, client=client).analyze(AUTH_REQUEST)
    assert {"api-security-agent", "unit-testing-agent", "code-review-agent"} <= set(
        analysis.selected_ids)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["extra_body"] == {"fallbacks": "default"}
    assert call["output_config"]["format"]["type"] == "json_schema"


def test_claude_analyzer_turns_refusal_into_analysis_error(registry):
    client = FakeClient(_message({}, stop_reason="refusal"))
    with pytest.raises(AnalysisError, match="declined"):
        claude_mod.ClaudeAnalyzer(registry, client=client).analyze(AUTH_REQUEST)


def test_claude_executor_maps_structured_output(registry):
    client = FakeClient(_message({
        "summary": "s", "deliverable": "d", "status": "completed",
        "sensitive_actions": ["file_deletion"], "additional_expertise": ["docker"],
    }))
    from sati.executors import AgentTask
    spec = registry.get("changelog-writer")
    task = AgentTask(spec, "r", "o", (), (), "claude-haiku-5-5")
    result = claude_mod.ClaudeExecutor(client=client).execute(task)
    assert result.sensitive_actions == (SensitiveAction.FILE_DELETION,)
    assert result.additional_expertise == ("docker",) and result.input_tokens == 11
    assert "extra_body" not in client.calls[0]  # Haiku: no server-side fallback
    assert client.calls[0]["output_config"]["effort"] == "low"


def test_claude_executor_rejects_truncated_output(registry):
    from sati.executors import AgentTask
    client = FakeClient(_message({}, stop_reason="max_tokens"))
    task = AgentTask(registry.get("docker-agent"), "r", "o", (), (), "claude-sonnet-5-5")
    with pytest.raises(ExecutionError, match="max_tokens"):
        claude_mod.ClaudeExecutor(client=client).execute(task)


# ---------------------------------------------------------------------- CLI
def test_cli_plan_and_run(capsys):
    assert main(["agents"]) == 0
    assert "202 agents registered" in capsys.readouterr().out
    assert main(["plan", AUTH_REQUEST]) == 0
    assert "193 stay INACTIVE" in capsys.readouterr().out
    assert main(["run", AUTH_REQUEST, "--non-interactive"]) == 0
    assert "SUCCESS" in capsys.readouterr().out
    assert main(["run", "Deploy to production", "--non-interactive"]) == 1


def test_cli_reports_empty_request(capsys):
    assert main(["plan", " "]) == 2
    assert "empty" in capsys.readouterr().err


# ------------------------------------------------- review-fix regressions
def test_tokens_from_failed_calls_count_against_budget(registry):
    def truncated(task):
        raise ExecutionError("cut off", input_tokens=30_000, output_tokens=40_000)

    report = make(registry, {"requirements-analyst": truncated},
                  resources=ResourceManager(token_budget=50_000)).run(AUTH_REQUEST)
    run = next(r for r in report.runs if r.agent_id == "requirements-analyst")
    assert run.attempts == 1 and run.state == S.STOPPED  # no retry once budget is spent
    assert report.total_input_tokens == 30_000 and report.total_output_tokens == 40_000
    assert all(r.state == S.STOPPED for r in report.runs)
    assert set(report.plan.agent_ids) == {r.agent_id for r in report.runs}


def test_new_agents_sharing_a_phase_run_in_one_stage(registry):
    asks = ExecutionResult("x", "y", additional_expertise=("docker", "kubernetes"))
    report = make(registry, {"code-review-agent": asks}).run(AUTH_REQUEST)
    release = [s for s in report.plan.stages if s.phase.name == "RELEASE"]
    assert len(release) == 1
    assert set(release[0].agent_ids) == {"docker-agent", "kubernetes-agent"}


def test_reassessment_skips_agents_that_overlap_one_already_running(registry):
    # wf2 live rerun: python-developer was added next to backend-developer, both wrote
    # api.py, and python-developer conflicted twice and was stopped.
    asks = ExecutionResult("x", "y", additional_expertise=("python-developer", "docker"))
    report = make(registry, {"software-architect": asks}).run(AUTH_REQUEST)
    ids = {r.agent_id for r in report.runs}
    assert "python-developer" not in ids and "docker-agent" in ids
    assert any("python-developer" in e and "overlaps backend-developer" in e
               for e in report.events)


def test_ambiguous_expertise_is_not_guessed(registry):
    assert HeuristicAnalyzer(registry).match_expertise("database") is None


def test_claude_analyzer_off_schema_output_raises_analysis_error(registry):
    client = FakeClient(_message({"objective": "x"}))  # missing fields
    with pytest.raises(AnalysisError, match="schema"):
        claude_mod.ClaudeAnalyzer(registry, client=client).analyze(AUTH_REQUEST)


def test_claude_executor_failure_carries_token_usage(registry):
    from sati.executors import AgentTask
    client = FakeClient(_message({"summary": "only"}))
    task = AgentTask(registry.get("docker-agent"), "r", "o", (), (), "claude-sonnet-5-5")
    with pytest.raises(ExecutionError) as info:
        claude_mod.ClaudeExecutor(client=client).execute(task)
    assert info.value.input_tokens == 11 and info.value.output_tokens == 7
