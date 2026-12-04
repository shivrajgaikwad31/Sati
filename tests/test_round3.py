"""Round-3 review fixes: failure classes, pause/resume, approvals, acceptance criteria,
claim checks, generalist fallback, deadline, lessons, handover, facts and remits."""

import json
import sys

import pytest

from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover, RecordingApprover
from sati.cache import result_from_dict, result_to_dict
from sati.cli import main
from sati.context import ContextManager
from sati.contract import parse_analysis, parse_result
from sati.executors import DryRunExecutor, ExecutionError
from sati.failures import FailureClass, classify_failure
from sati.intent import Intent
from sati.journal import RunJournal
from sati.lessons import BUILTIN_LESSONS, LessonStore
from sati.models import (AgentState, CriterionResult, ExecutionResult, FileChange,
                         OperatingMode, SensitiveAction)
from sati.orchestrator import MasterOrchestrator, report_status
from sati.prompts import agent_system_prompt
from sati.registry import AgentRegistry
from sati.remits import REMITS
from sati.services import PlatformServices
from sati.session import decode_session, encode_session

S = AgentState
PY = f'"{sys.executable}"'  # the interpreter path may contain spaces
FIX = "Add a count_by_tag() method to NoteStore in notes.py. Add a unit test."
CLEANUP = "Refactor the payment module and remove dead code"


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


def orchestrator(registry, executor, *, state_dir=None, approver=None, root=None,
                 test_command=None, **kw):
    services = PlatformServices.create(project_root=root, state_dir=state_dir,
                                       backoff_base=0.0, use_cache=False,
                                       test_command=test_command)
    return MasterOrchestrator(registry, HeuristicAnalyzer(registry), executor,
                              ApprovalGate(OperatingMode.REVIEW, approver or DenyAllApprover()),
                              services=services, **kw)


def run_of(report, agent_id):
    return next(r for r in report.runs if r.agent_id == agent_id)


class Calls(DryRunExecutor):
    """Dry-run executor that records every task it receives."""

    def __init__(self, script=None):
        super().__init__(script)
        self.tasks = []

    def execute(self, task):
        self.tasks.append(task)
        return super().execute(task)

    def ran(self, agent_id):
        return [t for t in self.tasks if t.spec.agent_id == agent_id]


class EditingCalls(Calls):
    """Pretends to edit files (edits enabled) so delivery checks apply."""

    edits_enabled = True


def change(path, content="x"):
    return FileChange(path, "added", content.encode(), None)


def fail_then(errors, result=None):
    """Raise each error in turn, then succeed."""
    queue = list(errors)

    def run(task):
        if queue:
            raise ExecutionError(queue.pop(0))
        return result or ExecutionResult(f"{task.spec.name} done", "ok")
    return run


# ------------------------------------------------------- failure classes
@pytest.mark.parametrize("error,expected", [
    ("python-developer: Claude Code timed out after 900s", FailureClass.TRANSIENT),
    ("analysis: Claude Code reported 529: Overloaded", FailureClass.TRANSIENT),
    ("x: Claude Code reported error: You've hit your session limit", FailureClass.LIMIT),
    ("x: could not start Claude Code ([WinError 2])", FailureClass.ENVIRONMENT),
    ("edit conflict on api.py", FailureClass.CONFLICT),
    ("x: output did not match the schema (KeyError('summary'))", FailureClass.SCHEMA),
    ("agent reported blocked: no access", FailureClass.BLOCKED),
    ("cost 0.0429 exceeded", FailureClass.OTHER),  # round-2: '429' inside a number
    # Review findings: current CLI limit wording, auth errors, agent-written text.
    ("x: Claude Code reported error: You've hit your limit - resets 3pm", FailureClass.LIMIT),
    ("x: Claude Code reported error: Invalid API key - Please run /login",
     FailureClass.ENVIRONMENT),
    ("agent reported blocked: session limit reached, could not start", FailureClass.BLOCKED),
    ("empty summary or deliverable", FailureClass.SCHEMA),
])
def test_failure_classification(error, expected):
    assert classify_failure(error) == expected


def test_transient_failure_retries_on_the_same_model(registry):
    executor = Calls({"python-developer": fail_then(["x: Claude Code timed out after 900s"])})
    report = orchestrator(registry, executor).run(FIX)
    first, second = executor.ran("python-developer")
    assert first.model == second.model  # a timeout is not the model's fault
    assert run_of(report, "python-developer").state == S.COMPLETED


def test_environment_failure_is_escalated_without_retry(registry):
    executor = Calls({"python-developer": fail_then(["x: could not start Claude Code"] * 3)})
    report = orchestrator(registry, executor).run(FIX)
    assert len(executor.ran("python-developer")) == 1
    assert run_of(report, "python-developer").state == S.STOPPED
    assert any("cannot run on this machine" in e for e in report.escalations)


# ------------------------------------------------------- pause and resume
def test_usage_limit_pauses_and_resume_finishes_without_redoing_work(registry, tmp_path):
    limit = "x: Claude Code reported error: session limit reached"
    executor = Calls({"unit-testing-agent": fail_then([limit])})
    paused = orchestrator(registry, executor, state_dir=tmp_path).run(FIX)
    assert report_status(paused) == "PAUSED" and paused.paused
    assert len(executor.ran("unit-testing-agent")) == 1  # no retry into the limit
    done_before = {t.spec.agent_id for t in executor.tasks}

    fresh = Calls()
    resumed = orchestrator(registry, fresh, state_dir=tmp_path).resume(paused.run_id)
    assert resumed.succeeded and resumed.run_id == paused.run_id
    rerun = {t.spec.agent_id for t in fresh.tasks}
    assert "unit-testing-agent" in rerun
    assert "python-developer" in done_before and "python-developer" not in rerun


def test_pending_approval_then_resume_with_approval(registry, tmp_path):
    first = orchestrator(registry, Calls(), state_dir=tmp_path, approver=RecordingApprover())
    report = first.run(CLEANUP)
    assert report_status(report) == "NEEDS_APPROVAL"
    assert ("dead-code-cleaner", "file_deletion") in report.pending_approvals
    assert run_of(report, "dead-code-cleaner").attempts == 0

    approved = frozenset({SensitiveAction.FILE_DELETION})
    executor = Calls()
    second = orchestrator(registry, executor, state_dir=tmp_path,
                          approver=RecordingApprover(approved))
    resumed = second.resume(report.run_id, approved)
    assert resumed.succeeded
    # The held agent runs, then the verifier re-checks the criteria; nothing else re-runs.
    assert [t.spec.agent_id for t in executor.tasks] == ["dead-code-cleaner",
                                                         "code-review-agent"]


def test_no_fix_round_does_held_work_and_resume_rechecks(registry, tmp_path):
    # Live approval run 2: the criteria fix round sent build-error-resolver, which
    # removed the dead code that dead-code-cleaner was waiting for approval to remove.
    root, state = tmp_path / "p", tmp_path / "s"
    root.mkdir()
    verdicts = iter([False, True])

    def review(task):
        return ExecutionResult("reviewed", "findings", criteria_results=tuple(
            CriterionResult(c, next(verdicts), "e") for c in task.criteria[:1]))
    script = {"code-review-agent": review,
              "dead-code-cleaner": ExecutionResult("removed", "ok",
                                                   changes=(change("pricing.py"),))}
    held = orchestrator(registry, EditingCalls(script), root=root, state_dir=state,
                        approver=RecordingApprover()).run(CLEANUP)
    assert report_status(held) == "NEEDS_APPROVAL"
    assert "build-error-resolver" not in {r.agent_id for r in held.runs}
    assert any("wait for approval" in e for e in held.escalations)

    approved = frozenset({SensitiveAction.FILE_DELETION})
    executor = EditingCalls(script)
    done = orchestrator(registry, executor, root=root, state_dir=state,
                        approver=RecordingApprover(approved)).resume(held.run_id, approved)
    assert [t.spec.agent_id for t in executor.tasks] == ["dead-code-cleaner",
                                                         "code-review-agent"]
    assert done.unmet_criteria == () and report_status(done) == "SUCCESS"


def test_agents_added_while_work_is_held_run_read_only(registry, tmp_path):
    # Live approval run 3: reassessment added python-developer, which removed the
    # dead code that dead-code-cleaner was waiting for approval to remove.
    ask = ExecutionResult("tests added", "ok",
                          additional_expertise=("Python Developer: remove the dead code",))
    executor = EditingCalls({"unit-testing-agent": ask})
    report = orchestrator(registry, executor, root=tmp_path,
                          approver=RecordingApprover()).run(CLEANUP)
    (added,) = executor.ran("python-developer")
    assert added.read_only and report_status(report) == "NEEDS_APPROVAL"
    assert any("wait for approval" in e for e in report.events)


def test_resume_without_approval_keeps_denied_agent_stopped(registry, tmp_path):
    report = orchestrator(registry, Calls(), state_dir=tmp_path,
                          approver=RecordingApprover()).run(CLEANUP)
    executor = Calls()
    again = orchestrator(registry, executor, state_dir=tmp_path,
                         approver=RecordingApprover()).resume(report.run_id)
    assert executor.tasks == [] and run_of(again, "dead-code-cleaner").state == S.STOPPED


def test_resume_needs_a_state_dir_and_a_known_run(registry, tmp_path):
    with pytest.raises(ValueError, match="state directory"):
        orchestrator(registry, Calls()).resume("x")
    with pytest.raises(ValueError, match="no checkpoint"):
        orchestrator(registry, Calls(), state_dir=tmp_path).resume("20260101-000000-abcd")
    with pytest.raises(ValueError, match="invalid run id"):
        RunJournal(tmp_path).load_checkpoint("../escape")


def test_session_checkpoint_round_trip(registry, tmp_path):
    report = orchestrator(registry, Calls(), state_dir=tmp_path).run(FIX)
    data = RunJournal(tmp_path).load_checkpoint(report.run_id)
    session = decode_session(data, registry)
    assert json.loads(json.dumps(encode_session(session))) == data
    assert {a: r.state for a, r in session.runs.items()} == {
        r.agent_id: r.state for r in report.runs}
    assert (tmp_path / ".gitignore").read_text() == "*\n"


def test_history_lists_finished_runs(registry, tmp_path):
    report = orchestrator(registry, Calls(), state_dir=tmp_path).run(FIX)
    rows = RunJournal(tmp_path).history()
    assert rows[0]["run_id"] == report.run_id and rows[0]["status"] == "SUCCESS"


# ---------------------------------------------------------- autonomy
def test_failing_specialist_hands_over_to_its_generalist(registry):
    errors = [f"x: Claude Code reported error: attempt {n}" for n in range(5)]
    executor = Calls({"python-developer": fail_then(errors)})
    report = orchestrator(registry, executor).run(FIX)
    assert run_of(report, "python-developer").state == S.STOPPED
    assert run_of(report, "backend-developer").state == S.COMPLETED
    assert any("fallback for python-developer" in e for e in report.events)


def test_run_deadline_stops_new_stages_and_resume_finishes(registry, tmp_path):
    ticks = iter([0.0] + [1_000.0] * 50)
    report = orchestrator(registry, Calls(), state_dir=tmp_path, max_run_seconds=60,
                          clock=lambda: next(ticks)).run(FIX)
    assert any("run deadline reached" in (r.error or "") for r in report.runs)
    assert any("essential check not run" in e for e in report.escalations)
    # Review: agents stopped by the run's own limits used to stay stopped on resume.
    resumed = orchestrator(registry, Calls(), state_dir=tmp_path).resume(report.run_id)
    assert resumed.succeeded


def test_pause_stops_retries_of_other_agents_in_the_batch(registry):
    limit = "x: Claude Code reported error: You've hit your limit"
    executor = Calls({"unit-testing-agent": fail_then([limit]),
                      "code-review-agent": fail_then(["x: output did not match the schema"])})
    report = orchestrator(registry, executor).run(FIX)
    assert report.paused and len(executor.ran("code-review-agent")) == 1


def test_resumed_agent_gets_fresh_retry_bookkeeping(registry, tmp_path):
    schema = "x: output did not match the schema (KeyError)"
    limit = "x: Claude Code reported error: session limit reached"
    executor = Calls({"unit-testing-agent": fail_then([schema, limit])})
    paused = orchestrator(registry, executor, state_dir=tmp_path).run(FIX)
    assert paused.paused
    again = Calls({"unit-testing-agent": fail_then([schema])})
    resumed = orchestrator(registry, again, state_dir=tmp_path).resume(paused.run_id)
    assert len(again.ran("unit-testing-agent")) == 2  # retried, not "repeated failure"
    assert resumed.succeeded


def test_auto_mode_still_asks_before_changing_execution_config(registry, tmp_path):
    script = {"python-developer": ExecutionResult("done", "ok",
                                                  changes=(change("conftest.py"),))}
    services = PlatformServices.create(project_root=tmp_path, backoff_base=0.0,
                                       use_cache=False)
    report = MasterOrchestrator(
        registry, HeuristicAnalyzer(registry), EditingCalls(script),
        ApprovalGate(OperatingMode.AUTO, DenyAllApprover()), services=services).run(FIX)
    assert run_of(report, "python-developer").state == S.STOPPED
    assert not (tmp_path / "conftest.py").exists()


def test_test_fix_re_checks_the_acceptance_criteria(registry, tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    check = (f"{PY} -c \"import pathlib,sys; "
             f"sys.exit(0 if pathlib.Path('fix.py').exists() else 1)\"")
    executor = EditingCalls(_criteria_script([(True, True), (True, True)]))
    report = orchestrator(registry, executor, root=root, test_command=check).run(FIX)
    assert len(executor.ran("code-review-agent")) == 2 and report.succeeded


def test_question_runs_read_only_and_is_not_undelivered(registry, tmp_path):
    executor = EditingCalls()
    report = orchestrator(registry, executor, root=tmp_path).run(
        "Explain how the orchestrator retries failed agents")
    assert report.plan.analysis.intent == Intent.QUESTION
    assert executor.tasks and all(t.read_only for t in executor.tasks)
    assert report.succeeded and not report.undelivered


# --------------------------------------------------- acceptance criteria
def test_default_criterion_reaches_the_verifier(registry):
    executor = Calls()
    orchestrator(registry, executor).run(FIX)
    (review,) = executor.ran("code-review-agent")
    assert review.criteria and "fulfils the request" in review.criteria[0]
    assert all(not t.criteria for t in executor.tasks if t is not review)


def _criteria_script(verdicts):
    analyst = ExecutionResult("requirements", "spec", acceptance_criteria=("A works", "B works"))
    rounds = iter(verdicts)

    def review(task):
        met = next(rounds)
        return ExecutionResult("reviewed", "findings", criteria_results=tuple(
            CriterionResult(c, ok, "evidence") for c, ok in zip(task.criteria, met)))
    return {"requirements-analyst": analyst, "code-review-agent": review,
            "python-developer": ExecutionResult("done", "ok", changes=(change("notes.py"),)),
            "build-error-resolver": ExecutionResult("fixed", "ok",
                                                    changes=(change("fix.py", "y"),))}


def test_unmet_criteria_trigger_a_fix_and_a_re_check(registry, tmp_path):
    executor = EditingCalls(_criteria_script([(True, False), (True, True)]))
    report = orchestrator(registry, executor, root=tmp_path).run(FIX)
    assert report.criteria == ("A works", "B works")
    assert len(executor.ran("code-review-agent")) == 2
    resolver = executor.ran("build-error-resolver")[0]
    assert any("B works" in text for _, text in resolver.upstream)
    assert report.unmet_criteria == () and report.succeeded


def test_unmet_criteria_without_edits_make_the_run_incomplete(registry):
    executor = Calls(_criteria_script([(True, False)]))
    report = orchestrator(registry, executor).run(FIX)
    assert report.unmet_criteria == ("B works",) and not report.succeeded
    assert any("acceptance criteria not met" in e for e in report.escalations)


def test_claimed_tests_without_a_test_file_are_escalated(registry, tmp_path):
    script = {"python-developer": ExecutionResult("done", "ok", changes=(change("notes.py"),)),
              "unit-testing-agent": ExecutionResult("Added unit tests for count_by_tag", "ok",
                                                    changes=(change("helper.py"),))}
    report = orchestrator(registry, EditingCalls(script), root=tmp_path).run(FIX)
    assert any("no test file was changed" in e for e in report.escalations)

    script["unit-testing-agent"] = ExecutionResult("Added unit tests", "ok",
                                                   changes=(change("tests/test_notes.py"),))
    ok = orchestrator(registry, EditingCalls(script), root=tmp_path / "b").run(FIX)
    assert not any("no test file" in e for e in ok.escalations)


# ------------------------------------------------------------- lessons
def test_builtin_lessons_match_round_two_failures():
    store = LessonStore()
    assert [lesson.name for lesson in store.matching("1 xpassed (strict)")] == [
        "unexpected-success"]
    assert store.matching("PermissionError: [WinError 32] in use")[0].name == "locked-file"
    assert store.matching("AssertionError: 1 != 2") == ()


def test_lessons_are_proposed_but_only_approved_ones_apply(tmp_path):
    path = tmp_path / "lessons.json"
    store = LessonStore(path)
    assert store.propose("E   KeyError: 'tags'\nKeyError in test_x") == ["exc-keyerror"]
    assert store.matching("KeyError: 'tags'") == ()  # candidate only
    data = json.loads(path.read_text())
    data["lessons"][0].update(advice="Check the dict keys.", approved=True)
    path.write_text(json.dumps(data))
    assert LessonStore(path).matching("KeyError: 'x'")[0].advice == "Check the dict keys."
    assert len(LessonStore(path).approved()) == len(BUILTIN_LESSONS) + 1


def test_red_tests_after_all_rounds_propose_a_lesson(registry, tmp_path):
    root, state = tmp_path / "p", tmp_path / "s"
    root.mkdir()
    check = f"{PY} -c \"import sys; print('ZeroDivisionError: boom'); sys.exit(1)\""
    attempts = iter(range(100))
    script = {"python-developer": ExecutionResult("done", "ok", changes=(change("notes.py"),)),
              "build-error-resolver": lambda t: ExecutionResult(
                  "tried", "ok", changes=(change(f"fix{next(attempts)}.py"),))}
    report = orchestrator(registry, EditingCalls(script), root=root, state_dir=state,
                          test_command=check).run(FIX)
    assert not report.succeeded
    entries = LessonStore(state / "lessons.json").entries
    assert entries[0]["pattern"] == "ZeroDivisionError" and entries[0]["approved"] is False


# ------------------------------------------------- context and prompts
def test_handover_replaces_the_summary_downstream(registry):
    script = {"requirements-analyst": ExecutionResult("summary text", "spec",
                                                      handover="HANDOVER: use NoteStore.tags")}
    executor = Calls(script)
    orchestrator(registry, executor).run(FIX)
    (developer,) = executor.ran("python-developer")
    upstream = " ".join(text for _, text in developer.upstream)
    assert "HANDOVER: use NoteStore.tags" in upstream and "summary text" not in upstream


def test_project_facts_persist_and_reach_agents(tmp_path):
    path = tmp_path / "knowledge.json"
    ContextManager(knowledge_path=path).remember_fact("test command", "pytest -q")
    ctx = ContextManager(knowledge_path=path)
    assert ctx.facts == {"test command": "pytest -q"}
    assert "Project fact - test command: pytest -q" in ctx._snapshot


def test_passing_test_command_is_remembered(registry, tmp_path):
    root, state = tmp_path / "p", tmp_path / "s"
    root.mkdir()
    check = f"{PY} -c \"pass\""
    script = {"python-developer": ExecutionResult("done", "ok", changes=(change("notes.py"),))}
    orchestrator(registry, EditingCalls(script), root=root, state_dir=state,
                 test_command=check).run(FIX)
    assert ContextManager(knowledge_path=state / "knowledge.json").facts["test command"] == check


def test_discovery_agents_are_not_told_to_write_code(registry):
    from sati.executors import AgentTask
    from sati.prompts import NO_EDIT_FALLBACK, agent_user_prompt

    def prompt(agent_id):
        return agent_user_prompt(AgentTask(registry.get(agent_id), "r", "o", (), (), "m"))
    assert NO_EDIT_FALLBACK not in prompt("requirements-analyst")
    assert NO_EDIT_FALLBACK in prompt("python-developer")


def test_remits_belong_to_registered_agents(registry):
    assert set(REMITS) <= {s.agent_id for s in registry.all()}
    assert "criteria_results" in agent_system_prompt(registry.get("code-review-agent"))
    assert "Working standards" not in agent_system_prompt(registry.get("docker-agent"))


# ------------------------------------------------------------ contract
def test_new_result_fields_parse_and_survive_the_cache():
    data = {"summary": "s", "deliverable": "d", "status": "completed",
            "sensitive_actions": [], "additional_expertise": [], "handover": "h",
            "acceptance_criteria": ["c1", " "],
            "criteria_results": [{"criterion": "c1", "met": False, "evidence": "e"}]}
    result = parse_result(data, {})
    assert result.handover == "h" and result.acceptance_criteria == ("c1",)
    assert result.criteria_results == (CriterionResult("c1", False, "e"),)
    cached = result_from_dict(result_to_dict(result))
    assert cached.criteria_results == result.criteria_results and cached.handover == "h"
    old = {k: v for k, v in data.items() if k not in ("handover", "acceptance_criteria",
                                                     "criteria_results")}
    assert parse_result(old, {}).handover == ""  # older agents' output still parses


def test_analysis_intent_from_model_or_rules(registry):
    base = {"objective": "o", "complexity": "low", "technologies": [],
            "is_new_application": False, "selections": []}
    assert parse_analysis(registry, "Explain x", {**base, "intent": "change"},
                          "m").intent == Intent.CHANGE
    assert parse_analysis(registry, "Explain x", base, "m").intent == Intent.QUESTION


# ----------------------------------------------------------------- CLI
def test_cli_pending_approval_resume_history_and_lessons(tmp_path, capsys):
    state, summary = tmp_path / "state", tmp_path / "out.json"
    common = ["--state-dir", str(state), "--pending-approvals", "--summary-json", str(summary)]
    assert main(["run", CLEANUP, *common]) == 4
    first = json.loads(summary.read_text())
    assert first["status"] == "NEEDS_APPROVAL"
    assert {"agent_id": "dead-code-cleaner", "action": "file_deletion"} in \
        first["pending_approvals"]
    assert main(["resume", first["run_id"], "--approve", "file_deletion", *common]) == 0
    assert json.loads(summary.read_text())["status"] == "SUCCESS"
    capsys.readouterr()
    assert main(["history", "--state-dir", str(state)]) == 0
    assert first["run_id"] in capsys.readouterr().out
    assert main(["lessons", "--state-dir", str(state)]) == 0
    assert "unexpected-success" in capsys.readouterr().out
    assert main(["resume", "missing-run", "--state-dir", str(state)]) == 2


# ------------------------------------------- code quality standard (section 16)
def test_every_code_writing_agent_gets_the_quality_standard(registry):
    from sati.standards import CODE_QUALITY_STANDARD
    for agent_id in ("python-developer", "unit-testing-agent", "docker-agent"):
        assert CODE_QUALITY_STANDARD in agent_system_prompt(registry.get(agent_id))
    for agent_id in ("requirements-analyst", "software-architect"):
        assert CODE_QUALITY_STANDARD not in agent_system_prompt(registry.get(agent_id))


def test_report_and_docs_roles_in_edit_phases_skip_the_quality_standard(registry):
    # The standard says "cover new behaviour ... with tests"; verdict and document
    # roles in VERIFY or RELEASE should not be steered into writing code.
    from sati.models import EDIT_PHASES
    from sati.standards import CODE_QUALITY_STANDARD, NON_CODE_ROLES
    for agent_id in ("bug-reporter", "qa-analyst", "user-manual-writer", "changelog-writer"):
        assert CODE_QUALITY_STANDARD not in agent_system_prompt(registry.get(agent_id))
    for agent_id in ("code-review-agent", "code-commenter", "e2e-testing-agent"):
        assert CODE_QUALITY_STANDARD in agent_system_prompt(registry.get(agent_id))
    for agent_id in NON_CODE_ROLES:  # no stale or pointless entries
        assert registry.get(agent_id).phase in EDIT_PHASES


def test_verifier_checks_the_quality_gate_after_a_build(registry):
    from sati.standards import QUALITY_GATE_CRITERIA
    executor = Calls()
    orchestrator(registry, executor).run(FIX)
    (review,) = executor.ran("code-review-agent")
    assert "fulfils the request" in review.criteria[0]
    assert review.criteria[1:] == QUALITY_GATE_CRITERIA


def test_unmet_quality_gate_triggers_a_fix_and_a_re_check(registry, tmp_path):
    executor = EditingCalls(_criteria_script([(True, True, True, False, True),
                                              (True, True, True, True, True)]))
    report = orchestrator(registry, executor, root=tmp_path).run(FIX)
    resolver = executor.ran("build-error-resolver")[0]
    assert any("Robustness" in text for _, text in resolver.upstream)
    assert len(executor.ran("code-review-agent")) == 2
    assert report.unmet_criteria == () and report.succeeded


def test_criteria_the_verifier_skipped_are_escalated(registry, tmp_path):
    executor = EditingCalls(_criteria_script([(True, True)]))
    report = orchestrator(registry, executor, root=tmp_path).run(FIX)
    assert any("did not report on 3 of 5" in e for e in report.escalations)


def test_test_fix_re_checks_the_quality_gate_without_analyst_criteria(registry, tmp_path):
    from sati.standards import QUALITY_GATE_CRITERIA
    root = tmp_path / "p"
    root.mkdir()
    check = (f"{PY} -c \"import pathlib,sys; "
             f"sys.exit(0 if pathlib.Path('fix.py').exists() else 1)\"")
    script = _criteria_script([(True,) * 4, (True,) * 4])
    script["requirements-analyst"] = ExecutionResult("requirements", "spec")  # no criteria
    executor = EditingCalls(script)
    report = orchestrator(registry, executor, root=root, test_command=check).run(FIX)
    reviews = executor.ran("code-review-agent")
    assert len(reviews) == 2 and reviews[1].criteria[1:] == QUALITY_GATE_CRITERIA
    assert report.succeeded
