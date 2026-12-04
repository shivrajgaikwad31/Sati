"""Fixes from the live agent-review run (20261204-121023-8b40).

That run ended SUCCESS, but three of its six escalations were false alarms from
the claim checks, and the criteria verifier ran in parallel with the testing
agent, judged the work before the tests existed and started a fix round that
had nothing to fix.
"""

import pytest

from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.evidence import claims_change, claims_tests, unbacked_change_claims
from sati.executors import DryRunExecutor
from sati.models import ExecutionResult, FileChange, OperatingMode, Phase
from sati.orchestrator import MasterOrchestrator
from sati.registry import AgentRegistry
from sati.services import PlatformServices

FIX = "Add a count_by_tag() method to NoteStore in notes.py. Add a unit test."


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


# ------------------------------------------------------------ false alarms
@pytest.mark.parametrize("summary", [
    # Verbatim from the live run.
    "Added NoteStore.remove(title) to notes.py. I wrote no tests, as instructed.",
    "The earlier reports were out of date. I changed nothing and ran nothing.",
    "notes.py remove() is correct: it deletes the first exact match, returns None and "
    "raises KeyError(title).",
    # Passive voice describes another agent's work.
    "remove() was added to notes.py and the tests were updated.",
])
def test_negated_descriptive_or_passive_wording_is_not_a_claim(summary):
    assert not claims_tests(summary)
    assert unbacked_change_claims(summary, ["notes.py"]) == ()


def test_descriptions_without_changes_do_not_count_as_claims():
    assert not claims_change("I changed nothing and ran nothing.")
    assert not claims_change("It deletes the first exact match and returns None.")


def test_real_claims_are_still_caught():
    assert claims_change("Implemented count_by_tag.")
    assert claims_tests("Added 11 pytest tests for NoteStore.remove to test_notes.py.")
    assert unbacked_change_claims(
        "Added count_by_tag to notes.py and updated store.py.", ["notes.py"]) == ("store.py",)
    # A negated clause next to a real claim does not hide the claim.
    assert unbacked_change_claims("Added remove to notes.py and changed nothing else.",
                                  []) == ("notes.py",)


# -------------------------------------------------- verifier runs last
def test_criteria_verifier_gets_its_own_stage_after_the_other_checks(registry):
    plan = MasterOrchestrator(registry, HeuristicAnalyzer(registry), DryRunExecutor(),
                              ApprovalGate(OperatingMode.REVIEW, DenyAllApprover())).plan(FIX)
    verify = [s.agent_ids for s in plan.stages if s.phase == Phase.VERIFY]
    assert verify[-1] == ("code-review-agent",)
    assert "unit-testing-agent" in verify[0]


class Editing(DryRunExecutor):
    edits_enabled = True

    def __init__(self, script):
        super().__init__(script)
        self.tasks = []

    def execute(self, task):
        self.tasks.append(task)
        return super().execute(task)


def test_verifier_sees_the_tests_written_in_its_phase(registry, tmp_path):
    script = {
        "python-developer": ExecutionResult("done", "ok",
                                            changes=(FileChange("notes.py", "added", b"x", None),)),
        "unit-testing-agent": ExecutionResult("tests", "ok", changes=(
            FileChange("tests/test_notes.py", "added", b"def test_x(): pass\n", None),)),
    }
    executor = Editing(script)
    services = PlatformServices.create(project_root=tmp_path, backoff_base=0.0,
                                       use_cache=False)
    MasterOrchestrator(registry, HeuristicAnalyzer(registry), executor,
                       ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()),
                       services=services).run(FIX)
    (review,) = [t for t in executor.tasks if t.spec.agent_id == "code-review-agent"]
    assert "tests/test_notes.py" in review.changed_files


# ------------------------------------- re-run 20261204-121843-71c3 findings
GLOB_EVIDENCE = ("The nine test_remove_* tests cover every case. test_add_and_list and the "
                 "search and count_by_tag tests are untouched.")  # verbatim


def test_a_wildcard_test_reference_matches_any_test_with_that_prefix(tmp_path):
    from sati.evidence import ProjectEvidence, cited_test_names

    assert cited_test_names("the test_remove_* tests") == ("test_remove_*",)
    (tmp_path / "test_notes.py").write_text(
        "def test_add_and_list():\n    pass\n\n\ndef test_remove_returns_none():\n    pass\n",
        encoding="utf-8")
    project = ProjectEvidence(tmp_path)
    assert project.missing(GLOB_EVIDENCE) == ()
    assert project.missing("the test_delete_* tests") == ("test_delete_*",)
    assert project.missing("test_remove_ passes") == ("test_remove_",)  # no '*': exact name


def test_verifier_is_asked_to_cite_a_file_for_every_criterion(registry):
    from sati.executors import AgentTask
    from sati.prompts import agent_user_prompt

    task = AgentTask(registry.get("code-review-agent"), "r", "o", (), (), "m",
                     criteria=("Robustness: errors are handled explicitly.",))
    prompt = agent_user_prompt(task)
    assert "at least one file" in prompt and "quality" in prompt


# ------------------------------------------------- estimates (live run 3)
REMOVE = ("Add a remove(title) method to NoteStore in notes.py that deletes the first note "
          "with that title and raises KeyError when no note has that title. Add unit tests.")
# Measured, run 20261204-122331-883e: (agent, input, cache read, cache write, output).
RUN3 = (("requirements-analyst", 6, 13198, 2958, 1464),
        ("python-developer", 6, 34659, 11096, 1044),
        ("unit-testing-agent", 5, 38252, 15026, 1619),
        ("code-review-agent", 3, 20406, 16161, 2563))


def test_claude_code_estimate_is_close_to_a_measured_live_run(registry, tmp_path):
    from sati.claude_code import ClaudeCodeExecutor
    from sati.routing import DEFAULT_PROFILES

    orchestrator = MasterOrchestrator(
        registry, HeuristicAnalyzer(registry), ClaudeCodeExecutor(tmp_path, allow_edits=True),
        ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()))
    plan = orchestrator.plan(REMOVE)
    assert [a for s in plan.stages for a in s.agent_ids] == [row[0] for row in RUN3]
    estimate = orchestrator.estimate(plan)

    actual_tokens = sum(sum(row[1:]) for row in RUN3)  # 158,466; the old estimate was ~20K
    assert 0.7 * actual_tokens <= estimate.tokens <= 1.4 * actual_tokens
    sonnet = next(p for p in DEFAULT_PROFILES if p.model == "claude-sonnet-5-5")
    actual_cost = sum(sonnet.cost(i, o, r, w) for _, i, r, w, o in RUN3)
    assert 0.6 * actual_cost <= estimate.cost_usd <= 1.6 * actual_cost


def test_read_only_runs_are_estimated_as_read_only_sessions(registry, tmp_path):
    from sati.claude_code import ClaudeCodeExecutor

    orchestrator = MasterOrchestrator(
        registry, HeuristicAnalyzer(registry), ClaudeCodeExecutor(tmp_path, allow_edits=True),
        ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()))
    change = orchestrator.estimate(orchestrator.plan(REMOVE))
    question = orchestrator.estimate(orchestrator.plan("Explain how NoteStore.search works"))
    per_change = change.tokens / len(change.per_agent)
    per_question = question.tokens / len(question.per_agent)
    assert per_question < per_change / 2


# ------------------------------------ earlier attempts stay on the record
def test_a_re_check_keeps_the_earlier_review_on_the_record(registry, tmp_path):
    # Live run 20261204-121023-8b40: the re-check replaced the first review, so its
    # two unmet criteria and its high finding could no longer be traced.
    from sati.models import CriterionResult, Finding
    from sati.reporting import report_summary
    from sati.session import decode_session, encode_session  # noqa: F401

    verdicts = iter([False, True])

    def review(task):
        met = next(verdicts)
        return ExecutionResult("reviewed", "review", criteria_results=tuple(
            CriterionResult(c, met, "notes.py") for c in task.criteria), findings=() if met
            else (Finding("high", "notes.py", 3, "remove() is missing", "add it"),))

    script = {"python-developer": ExecutionResult(
                  "done", "ok", changes=(FileChange("notes.py", "added", b"x", None),)),
              "build-error-resolver": ExecutionResult(
                  "fixed", "ok", changes=(FileChange("fix.py", "added", b"y", None),)),
              "code-review-agent": review}
    state = tmp_path / "state"
    services = PlatformServices.create(project_root=tmp_path / "p", state_dir=state,
                                       backoff_base=0.0, use_cache=False)
    (tmp_path / "p").mkdir()
    report = MasterOrchestrator(registry, HeuristicAnalyzer(registry), Editing(script),
                                ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()),
                                services=services).run(FIX)
    assert report.succeeded
    (earlier,) = [r for r in report.superseded if r.agent_id == "code-review-agent"]
    assert not all(c.met for c in earlier.result.criteria_results)

    summary = report_summary(report)
    (row,) = [r for r in summary["superseded"] if r["agent_id"] == "code-review-agent"]
    assert row["unmet_criteria"] and "remove() is missing" in row["findings"][0]

    from sati.journal import RunJournal
    checkpoint = RunJournal(state).load_checkpoint(report.run_id)
    assert decode_session(checkpoint, registry).superseded[0].agent_id == "code-review-agent"
