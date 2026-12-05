"""Recording how many tool turns each Claude Code session used.

The turn limits by complexity (LOW 12, MEDIUM 16, HIGH 24) were a judgement,
because no run recorded turns. Each session's ``num_turns`` is now kept, per
agent call, so ``sati history --turns`` can show whether the limits fit.
"""

import json
import subprocess

import pytest

from sati import claude_code as cc
from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.cli import main
from sati.executors import AgentTask, DryRunExecutor, ExecutionError
from sati.models import ExecutionResult, OperatingMode, TurnSample
from sati.orchestrator import MasterOrchestrator
from sati.registry import AgentRegistry
from sati.reporting import report_summary
from sati.services import PlatformServices
from sati.session import decode_session, encode_session
from sati.usage import render_turns, turn_table

FIX = "Add a count_by_tag() method to NoteStore in notes.py. Add a unit test."
OK = {"summary": "done", "deliverable": "d", "status": "completed", "sensitive_actions": [],
      "additional_expertise": [], "findings": []}


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


class FakeRunner:
    def __init__(self, payload):
        self.payload = payload

    def __call__(self, cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, json.dumps(self.payload), "")


@pytest.fixture
def fake_claude(monkeypatch):
    monkeypatch.setenv(cc.CLAUDE_BIN_ENV, "claude-test")


def a_task(registry):
    return AgentTask(registry.get("backend-developer"), "req", "obj", (), (),
                     "claude-sonnet-5-5")


# ------------------------------------------------------------- executor
def test_usage_includes_the_sessions_turns():
    assert cc.usage_from({"num_turns": 7, "usage": {}})["turns"] == 7
    assert cc.usage_from({"usage": {}})["turns"] == 0


@pytest.mark.usefixtures("fake_claude")
def test_a_result_carries_its_turns(registry):
    payload = {"subtype": "success", "is_error": False, "num_turns": 9, "usage": {},
               "structured_output": OK}
    result = cc.ClaudeCodeExecutor(runner=FakeRunner(payload)).execute(a_task(registry))
    assert result.turns == 9


@pytest.mark.usefixtures("fake_claude")
def test_a_session_that_ran_out_of_turns_reports_them(registry):
    payload = {"subtype": "error_max_turns", "is_error": True, "num_turns": 13, "usage": {}}
    with pytest.raises(ExecutionError) as caught:
        cc.ClaudeCodeExecutor(runner=FakeRunner(payload)).execute(a_task(registry))
    assert caught.value.turns == 13


# --------------------------------------------------------- orchestrator
def run(registry, script, state_dir=None):
    services = PlatformServices.create(state_dir=state_dir, backoff_base=0.0, use_cache=False)
    return MasterOrchestrator(registry, HeuristicAnalyzer(registry), DryRunExecutor(script),
                              ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()),
                              services=services).run(FIX)


def test_the_report_keeps_one_sample_per_session_including_failures(registry):
    attempts = []

    def out_of_turns_then_done(task):
        attempts.append(task)
        if len(attempts) == 1:
            raise ExecutionError("python-developer: Claude Code reported error_max_turns: ",
                                 turns=13)
        return ExecutionResult("done", "ok", turns=8)

    report = run(registry, {"python-developer": out_of_turns_then_done,
                            "unit-testing-agent": ExecutionResult("t", "ok", turns=5)})
    samples = [s for s in report.turn_samples if s.agent_id == "python-developer"]
    assert [(s.turns, s.hit_limit) for s in samples] == [(13, True), (8, False)]
    assert TurnSample("unit-testing-agent", 5, False, False) in report.turn_samples


def test_sessions_without_turn_counts_are_not_sampled(registry):
    report = run(registry, {})  # dry-run results report no turns
    assert report.turn_samples == ()


def test_the_run_record_has_complexity_and_turns(registry):
    report = run(registry, {"python-developer": ExecutionResult("done", "ok", turns=8)})
    summary = report_summary(report)
    assert summary["complexity"] == report.plan.analysis.complexity.value
    assert {"agent_id": "python-developer", "turns": 8, "hit_limit": False,
            "edits": False} in summary["turns"]


def test_turn_samples_survive_a_checkpoint(registry, tmp_path):
    report = run(registry, {"python-developer": ExecutionResult("done", "ok", turns=8)},
                 tmp_path)
    checkpoint = next(tmp_path.rglob("checkpoint.json"))
    data = json.loads(checkpoint.read_text(encoding="utf-8"))
    session = decode_session(data, registry)
    assert session.turn_samples == list(report.turn_samples)
    assert encode_session(session)["turn_samples"] == data["turn_samples"]


# ----------------------------------------------------------- history
HISTORY = [
    {"complexity": "low", "turns": [
        {"agent_id": "a", "turns": 4, "hit_limit": False, "edits": False},
        {"agent_id": "b", "turns": 10, "hit_limit": False, "edits": True},
        {"agent_id": "b", "turns": 13, "hit_limit": True, "edits": True}]},
    {"complexity": "low", "turns": [
        {"agent_id": "a", "turns": 6, "hit_limit": False, "edits": False}]},
    {"complexity": "high"},  # an older record without turns
]


def test_turn_table_groups_sessions_by_complexity_and_editing():
    table = turn_table(HISTORY)
    assert table[("low", False)] == {"sessions": 2, "median": 5, "max": 6, "at_limit": 0}
    assert table[("low", True)] == {"sessions": 2, "median": 11.5, "max": 13, "at_limit": 1}
    assert ("high", False) not in table


def test_render_turns_shows_the_current_limit():
    text = render_turns(turn_table(HISTORY))
    assert "low" in text and str(cc.MAX_TURNS_BY_COMPLEXITY[cc.Complexity.LOW]) in text
    assert render_turns({}).startswith("no finished runs with turn records")


def test_history_turns_command(tmp_path, capsys, registry):
    run(registry, {"python-developer": ExecutionResult("done", "ok", turns=8)}, tmp_path)
    assert main(["history", "--turns", "--state-dir", str(tmp_path)]) == 0
    assert "read-only" in capsys.readouterr().out
