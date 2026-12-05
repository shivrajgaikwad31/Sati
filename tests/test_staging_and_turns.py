"""Open items 4 and 5 from the round-3 review.

4: security and other reviewers ran in the same stage as the test-writing agent,
   so they judged the change before its tests existed.
5: every Claude Code session got a flat --max-turns 12, whatever the task.
"""

import json
import subprocess
from dataclasses import replace

import pytest

from sati import claude_code as cc
from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.executors import AgentTask, DryRunExecutor
from sati.models import Complexity, ExecutionResult, FileChange, OperatingMode, Phase
from sati.orchestrator import MasterOrchestrator
from sati.registry import AgentRegistry
from sati.services import PlatformServices

SECURED = "Add a GraphQL endpoint for notes with auth"


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


def master(registry, executor=None, services=None):
    return MasterOrchestrator(registry, HeuristicAnalyzer(registry),
                              executor or DryRunExecutor(),
                              ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()),
                              services=services)


def verify_stages(plan):
    return [s.agent_ids for s in plan.stages if s.phase == Phase.VERIFY]


# ------------------------------------------- 4: test writers before reviewers
def test_test_writers_run_before_the_security_reviewer(registry):
    stages = verify_stages(master(registry).plan(SECURED))
    assert stages == [("unit-testing-agent",), ("api-security-agent",),
                      ("code-review-agent",)]


def test_several_reviewers_still_run_in_parallel_after_the_tests(registry):
    request = "Add a login endpoint with password hashing and unit tests"
    stages = verify_stages(master(registry).plan(request))
    assert stages[0] == ("unit-testing-agent",)
    assert set(stages[1]) == {"api-security-agent", "cryptography-specialist"}
    assert stages[-1] == ("code-review-agent",)


def test_a_phase_without_test_writers_keeps_one_stage(registry):
    from sati.planner import build_plan

    analysis = HeuristicAnalyzer(registry).analyze(SECURED)
    reviewers_only = replace(analysis, selections=tuple(
        s for s in analysis.selections if s.agent_id != "unit-testing-agent"))
    stages = verify_stages(build_plan(registry, reviewers_only, max_parallel=4))
    assert stages == [("api-security-agent",), ("code-review-agent",)]


class Editing(DryRunExecutor):
    edits_enabled = True

    def __init__(self, script):
        super().__init__(script)
        self.tasks = []

    def execute(self, task):
        self.tasks.append(task)
        return super().execute(task)


def test_security_reviewer_sees_the_tests_written_in_its_phase(registry, tmp_path):
    executor = Editing({
        "graphql-developer": ExecutionResult("done", "ok", changes=(
            FileChange("api.py", "added", b"x = 1\n", None),)),
        "unit-testing-agent": ExecutionResult("tests", "ok", changes=(
            FileChange("tests/test_api.py", "added", b"def test_x(): pass\n", None),)),
    })
    services = PlatformServices.create(project_root=tmp_path, backoff_base=0.0,
                                       use_cache=False)
    master(registry, executor, services).run(SECURED)
    (review,) = [t for t in executor.tasks if t.spec.agent_id == "api-security-agent"]
    assert "tests/test_api.py" in review.changed_files


# ------------------------------------------------- 5: turns by complexity
class FakeRunner:
    def __init__(self):
        self.cmds = []

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        out = {"type": "result", "subtype": "success", "is_error": False, "usage": {},
               "structured_output": {"summary": "done", "deliverable": "d",
                                     "status": "completed", "sensitive_actions": [],
                                     "additional_expertise": [], "findings": []}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")


@pytest.fixture
def fake_claude(monkeypatch):
    monkeypatch.setenv(cc.CLAUDE_BIN_ENV, "claude-test")


def turns(cmd):
    return int(cmd[cmd.index("--max-turns") + 1])


def a_task(registry, complexity):
    return AgentTask(registry.get("backend-developer"), "req", "obj", (), (),
                     "claude-sonnet-5-5", complexity=complexity)


@pytest.mark.usefixtures("fake_claude")
def test_session_turns_follow_task_complexity(registry):
    runner = FakeRunner()
    executor = cc.ClaudeCodeExecutor(runner=runner)
    for level in Complexity:
        executor.execute(a_task(registry, level))
    low, medium, high = (turns(c) for c in runner.cmds)
    # LOW keeps the limit the live runs succeeded with; harder tasks get more room.
    assert low == cc.DEFAULT_MAX_TURNS
    assert low < medium < high


@pytest.mark.usefixtures("fake_claude")
def test_an_explicit_turn_limit_overrides_complexity(registry):
    runner = FakeRunner()
    cc.ClaudeCodeExecutor(max_turns=6, runner=runner).execute(
        a_task(registry, Complexity.HIGH))
    assert turns(runner.cmds[0]) == 6


def test_the_master_passes_the_analysed_complexity_to_each_task(registry):
    executor = Editing({})
    master(registry, executor).run(SECURED)
    analysed = HeuristicAnalyzer(registry).analyze(SECURED).complexity
    assert executor.tasks and {t.complexity for t in executor.tasks} == {analysed}


def test_tasks_default_to_medium_complexity(registry):
    task = a_task(registry, Complexity.LOW)
    assert replace(task, complexity=Complexity.MEDIUM) == AgentTask(
        task.spec, "req", "obj", (), (), "claude-sonnet-5-5")
