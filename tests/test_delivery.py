"""Approved-change delivery, path safety and Master-run tests (audit round-1 fixes)."""

import sys

import pytest

from sati import workspace
from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.models import AgentState, ExecutionResult, FileChange, OperatingMode, SensitiveAction
from sati.orchestrator import MasterOrchestrator
from sati.registry import AgentRegistry
from sati.services import PlatformServices
from sati.testing import run_tests

S = AgentState
FIX = "Add a count_by_tag() method to NoteStore in notes.py. Add a unit test."


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


class Approver:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    def approve(self, agent_id, action, context):
        self.asked.append((agent_id, action))
        return self.answer


def change(path, content, base=None, action=None):
    return FileChange(path, action or ("modified" if base else "added"),
                      content.encode() if content is not None else None, base)


class Editing:
    """Executor whose agents return the configured file changes."""

    name = "editing"

    def __init__(self, changes_by_agent, sensitive=None):
        self.changes = changes_by_agent
        self.sensitive = sensitive or {}
        self.calls = []

    def execute(self, task):
        self.calls.append(task)
        changes = self.changes.get(task.spec.agent_id, ())
        if callable(changes):
            changes = changes(task)
        return ExecutionResult(f"{task.spec.name} done", "ok", changes=tuple(changes),
                               sensitive_actions=self.sensitive.get(task.spec.agent_id, ()))


def build(registry, executor, root, *, approver=None, test_command=None):
    services = PlatformServices.create(project_root=root, backoff_base=0.0,
                                       test_command=test_command, use_cache=False)
    return MasterOrchestrator(registry, HeuristicAnalyzer(registry), executor,
                              ApprovalGate(OperatingMode.REVIEW, approver or DenyAllApprover()),
                              services=services)


def run_of(report, agent_id):
    return next(r for r in report.runs if r.agent_id == agent_id)


# ----------------------------------------------------------- workspace
def test_safe_path_rejects_escapes(tmp_path):
    for bad in ("../x.py", str(tmp_path.parent / "x.py")):
        with pytest.raises(workspace.UnsafePathError):
            workspace.safe_path(tmp_path, bad)
    assert workspace.safe_path(tmp_path, "pkg/a.py") == (tmp_path / "pkg" / "a.py").resolve()


def test_conflict_detection(tmp_path):
    (tmp_path / "a.py").write_text("one")
    base = workspace.snapshot(tmp_path)["a.py"]
    edit = (change("a.py", "two", base),)
    assert workspace.conflicts(tmp_path, edit) == []
    (tmp_path / "a.py").write_text("changed meanwhile")
    assert workspace.conflicts(tmp_path, edit) == ["a.py"]
    assert workspace.conflicts(tmp_path, (change("a.py", "new"),)) == ["a.py"]


# ------------------------------------------------------- orchestrator
def test_changes_are_applied_only_after_the_result_is_accepted(registry, tmp_path):
    executor = Editing({"python-developer": [change("notes.py", "def count_by_tag(): ...")]})
    report = build(registry, executor, tmp_path).run(FIX)
    assert (tmp_path / "notes.py").read_text() == "def count_by_tag(): ..."
    assert report.files_changed == ("notes.py",)
    assert any(e.startswith("[APPLIED] python-developer") for e in report.events)


def test_rejected_result_changes_are_never_applied(registry, tmp_path):
    executor = Editing({"python-developer": [change("notes.py", "unsafe")]},
                       sensitive={"python-developer": (SensitiveAction.SECURITY_DECISION,)})
    report = build(registry, executor, tmp_path).run(FIX)
    assert run_of(report, "python-developer").state == S.STOPPED  # human approval denied
    assert not (tmp_path / "notes.py").exists() and report.files_changed == ()


def test_deletions_need_their_own_approval(registry, tmp_path):
    (tmp_path / "old.py").write_text("x")
    base = workspace.snapshot(tmp_path)["old.py"]
    executor = Editing({"python-developer": [FileChange("old.py", "deleted", None, base)]})
    denied = build(registry, executor, tmp_path).run(FIX)
    assert run_of(denied, "python-developer").state == S.STOPPED
    assert (tmp_path / "old.py").exists()
    approver = Approver(True)
    build(registry, executor, tmp_path, approver=approver).run(FIX)
    assert ("python-developer", SensitiveAction.FILE_DELETION) in approver.asked
    assert not (tmp_path / "old.py").exists()


def test_edit_conflict_fails_then_retries_on_fresh_state(registry, tmp_path):
    (tmp_path / "notes.py").write_text("v1")
    stale = workspace.snapshot(tmp_path)["notes.py"]
    (tmp_path / "notes.py").write_text("v2 (someone else)")
    attempts = {"n": 0}

    def edit(task):
        attempts["n"] += 1
        base = stale if attempts["n"] == 1 else workspace.snapshot(tmp_path)["notes.py"]
        return [change("notes.py", f"edit {attempts['n']}", base)]

    report = build(registry, Editing({"python-developer": edit}), tmp_path).run(FIX)
    run = run_of(report, "python-developer")
    assert S.FAILED in run.history and run.state == S.COMPLETED
    assert (tmp_path / "notes.py").read_text() == "edit 2"


def test_conflict_retry_keeps_the_model_tier(registry, tmp_path):
    # Round-2 finding: a conflict retry climbed sonnet -> opus as if the model had failed.
    (tmp_path / "notes.py").write_text("v1")
    stale = workspace.snapshot(tmp_path)["notes.py"]
    (tmp_path / "notes.py").write_text("v2 (someone else)")
    seen = []

    def edit(task):
        seen.append(task.model)
        base = stale if len(seen) == 1 else workspace.snapshot(tmp_path)["notes.py"]
        return [change("notes.py", f"edit {len(seen)}", base)]

    report = build(registry, Editing({"python-developer": edit}), tmp_path).run(FIX)
    assert any("edit conflict" in e for e in report.events)
    assert len(seen) == 2 and seen[0] == seen[1]


def test_build_run_that_applies_nothing_is_incomplete(registry, tmp_path):
    # Round-2 finding: every agent COMPLETED, nothing was applied, the run said SUCCESS.
    executor = Editing({})
    executor.edits_enabled = True
    report = build(registry, executor, tmp_path).run(FIX)
    assert all(r.state == S.COMPLETED for r in report.runs)
    assert not report.succeeded
    assert any("no change was applied" in e for e in report.escalations)


def test_read_only_runs_are_not_flagged_for_applying_nothing(registry, tmp_path):
    report = build(registry, Editing({}), tmp_path).run(FIX)  # edits not enabled
    assert report.succeeded and report.escalations == ()


DOCS = "Write technical documentation and a short user guide for notes_service.py."


class AsksForTests(Editing):
    """The documentation agent asks for a tester, as in round-2 workflow 5."""

    def execute(self, task):
        result = super().execute(task)
        if task.spec.agent_id == "documentation-agent":
            from dataclasses import replace
            return replace(result, additional_expertise=("unit testing",))
        return result


def test_agents_added_to_a_request_without_code_changes_run_read_only(registry, tmp_path):
    executor = AsksForTests({})
    report = build(registry, executor, tmp_path).run(DOCS)
    tasks = {t.spec.agent_id: t for t in executor.calls}
    assert not tasks["documentation-agent"].read_only  # planned: may write the docs
    assert tasks["unit-testing-agent"].read_only  # added: may not change the project
    assert any("read-only" in e for e in report.events)


def test_agents_added_to_a_build_request_keep_edit_rights(registry, tmp_path):
    executor = AsksForTests({})
    build(registry, executor, tmp_path).run(FIX)
    assert not any(t.read_only for t in executor.calls)


def test_changed_tests_without_a_test_command_are_escalated(registry, tmp_path):
    executor = Editing({"python-developer": [change("notes.py", "x = 1"),
                                             change("test_notes.py", "def test(): ...")]})
    report = build(registry, executor, tmp_path).run(FIX)
    assert any("test_notes.py" in e and "no test command" in e for e in report.escalations)


# ----------------------------------------------------- Master test runs
PY = f'"{sys.executable}"'


def test_run_tests_reports_pass_and_failure(tmp_path):
    ok = run_tests(f"{PY} -c \"print('fine')\"", tmp_path)
    bad = run_tests(f"{PY} -c \"import sys; print('boom'); sys.exit(3)\"", tmp_path)
    assert ok.passed and ok.exit_code == 0
    assert not bad.passed and bad.exit_code == 3 and "boom" in bad.output_tail
    assert not run_tests("definitely-not-a-command-xyz", tmp_path).passed


def test_failing_tests_trigger_one_remediation_round(registry, tmp_path):
    check = (f"{PY} -c \"import pathlib,sys; "
             f"sys.exit(0 if pathlib.Path('fixed.txt').exists() else 1)\"")
    executor = Editing({
        "python-developer": [change("notes.py", "code")],
        "build-error-resolver": [change("fixed.txt", "yes")],
    })
    report = build(registry, executor, tmp_path, test_command=check).run(FIX)
    assert [t.passed for t in report.test_runs] == [False, True]
    assert run_of(report, "build-error-resolver").state == S.COMPLETED
    fixer = next(t for t in executor.calls if t.spec.agent_id == "build-error-resolver")
    assert fixer.upstream[0][0] == "Master Orchestrator test run"  # failures were passed on
    assert report.escalations == ()


def test_tests_still_failing_are_escalated_not_hidden(registry, tmp_path):
    executor = Editing({"python-developer": [change("notes.py", "code")],
                        "build-error-resolver": [change("more.py", "still broken")]})
    report = build(registry, executor, tmp_path,
                   test_command=f"{PY} -c \"import sys; sys.exit(1)\"").run(FIX)
    # Initial run plus one per remediation round (default 2), then escalated.
    assert len(report.test_runs) == 3 and not report.test_runs[-1].passed
    assert any("tests still failing after 2" in e for e in report.escalations)


def test_no_test_run_without_changes(registry, tmp_path):
    report = build(registry, Editing({}), tmp_path,
                   test_command=f"{PY} -c \"import sys; sys.exit(1)\"").run(FIX)
    assert report.test_runs == ()


# ------------------------------------------- review fixes (round-2 prep)
def test_apply_is_all_or_nothing(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("old a")
    base = workspace.snapshot(tmp_path)["a.py"]
    changes = (change("a.py", "new a", base), change("b.py", "new b"))
    real_replace, calls = workspace.os.replace, []

    def flaky_replace(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise PermissionError("file is locked")
        real_replace(src, dst)

    monkeypatch.setattr(workspace.os, "replace", flaky_replace)
    with pytest.raises(workspace.ApplyError):
        workspace.apply(tmp_path, changes)
    assert (tmp_path / "a.py").read_text() == "old a"  # first write rolled back
    assert not (tmp_path / "b.py").exists()
    assert not list(tmp_path.glob("*" + workspace.STAGE_SUFFIX))


def test_failed_apply_fails_the_run_instead_of_crashing(registry, tmp_path, monkeypatch):
    def broken(root, changes):
        raise workspace.ApplyError("locked")

    monkeypatch.setattr(workspace, "apply", broken)
    executor = Editing({"python-developer": [change("notes.py", "x")]})
    report = build(registry, executor, tmp_path).run(FIX)
    run = run_of(report, "python-developer")
    assert S.FAILED in run.history and report.files_changed == ()


def test_file_growing_past_the_limit_is_not_a_deletion(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "MAX_TRACKED_BYTES", 10)
    (tmp_path / "data.txt").write_text("small")
    before = workspace.snapshot(tmp_path)
    (tmp_path / "data.txt").write_text("much larger than ten bytes")
    found = workspace.diff(before, tmp_path)
    assert found.changes == ()
    assert "data.txt" in found.notes[0]


def test_output_under_ignored_folders_is_reported(tmp_path):
    before = workspace.snapshot(tmp_path)
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "gen.py").write_text("x")
    found = workspace.diff(before, tmp_path)
    assert found.changes == () and "build/gen.py" in found.notes[0]


def test_symlinks_are_not_followed(tmp_path):
    secret = tmp_path.parent / f"{tmp_path.name}-secret.txt"
    secret.write_text("private key")
    try:
        (tmp_path / "link.txt").symlink_to(secret)
    except OSError:
        pytest.skip("symlinks not permitted on this machine")
    assert "link.txt" not in workspace.snapshot(tmp_path)
    copy = tmp_path.parent / f"{tmp_path.name}-copy"
    workspace.copy_project(tmp_path, copy)
    assert (copy / "link.txt").is_symlink()


def test_execution_config_changes_need_approval(registry, tmp_path):
    executor = Editing({"python-developer": [change("conftest.py", "import os")]})
    denied = build(registry, executor, tmp_path).run(FIX)
    assert run_of(denied, "python-developer").state == S.STOPPED
    assert not (tmp_path / "conftest.py").exists()
    assert workspace.execution_config_paths((
        change(".github/workflows/ci.yml", "x"), change("src/app.py", "x"),
        change("pkg/package.json", "{}"))) == [".github/workflows/ci.yml", "pkg/package.json"]


@pytest.mark.parametrize("output", [
    "FAILED (expected failures=12, unexpected successes=1)",  # unittest
    "1 xpassed (strict)\n[XPASS(strict)] test_sec4",  # pytest strict xfail
])
def test_unexpected_success_tells_the_resolver_to_remove_the_marker(registry, tmp_path, output):
    # wf2 live rerun: a known-defect test passed after another agent fixed the defect,
    # and the one remediation round did not clear it.
    check = f"{PY} -c \"import sys; print({output!r}); sys.exit(1)\""
    executor = Editing({"python-developer": [change("notes.py", "code")]})
    build(registry, executor, tmp_path, test_command=check).run(FIX)
    fixer = next(t for t in executor.calls if t.spec.agent_id == "build-error-resolver")
    guidance = " ".join(text for _, text in fixer.upstream)
    assert "remove its expected-failure marker" in guidance


def test_tests_still_failing_after_remediation_make_the_run_incomplete(registry, tmp_path):
    # wf2 live rerun 2: final Master test run FAILED and was escalated, yet the run
    # reported SUCCESS because every agent had COMPLETED.
    check = f"{PY} -c \"import sys; sys.exit(1)\""
    executor = Editing({"python-developer": [change("notes.py", "code")]})
    report = build(registry, executor, tmp_path, test_command=check).run(FIX)
    assert all(r.state == S.COMPLETED for r in report.runs)
    assert report.test_runs and not report.test_runs[-1].passed
    assert not report.succeeded


def test_second_remediation_round_runs_when_tests_stay_red(registry, tmp_path):
    # wf2 live rerun 2: one repair round misdiagnosed the failure and the run ended red.
    check = (f"{PY} -c \"import pathlib,sys; "
             f"sys.exit(0 if pathlib.Path('fixed.txt').exists() else 1)\"")
    rounds = {"n": 0}

    def resolver(task):
        rounds["n"] += 1
        return [change("fixed.txt", "yes")] if rounds["n"] == 2 else [change(
            f"attempt{rounds['n']}.txt", "no")]

    executor = Editing({"python-developer": [change("notes.py", "code")],
                        "build-error-resolver": resolver})
    report = build(registry, executor, tmp_path, test_command=check).run(FIX)
    assert [t.passed for t in report.test_runs] == [False, False, True]
    assert report.succeeded and report.escalations == ()


def test_locked_file_failure_tells_the_resolver_a_handle_is_still_open(registry, tmp_path):
    # Verbatim wf2 error: generated tests left SQLite connections open on Windows.
    output = ("PermissionError: [WinError 32] The process cannot access the file because "
              "it is being used by another process: t.db")
    check = f"{PY} -c \"import sys; print({output!r}); sys.exit(1)\""
    executor = Editing({"python-developer": [change("notes.py", "code")]})
    build(registry, executor, tmp_path, test_command=check).run(FIX)
    fixer = next(t for t in executor.calls if t.spec.agent_id == "build-error-resolver")
    guidance = " ".join(text for _, text in fixer.upstream)
    assert "still open" in guidance and "close" in guidance


def test_ordinary_failure_gets_no_marker_guidance(registry, tmp_path):
    check = f"{PY} -c \"import sys; print('1 failed'); sys.exit(1)\""
    executor = Editing({"python-developer": [change("notes.py", "code")]})
    build(registry, executor, tmp_path, test_command=check).run(FIX)
    fixer = next(t for t in executor.calls if t.spec.agent_id == "build-error-resolver")
    assert "expected-failure marker" not in " ".join(text for _, text in fixer.upstream)


def test_test_command_that_cannot_start_is_escalated_not_remediated(registry, tmp_path):
    executor = Editing({"python-developer": [change("notes.py", "code")]})
    report = build(registry, executor, tmp_path,
                   test_command="definitely-not-a-command-xyz").run(FIX)
    assert not report.test_runs[0].launched
    assert "build-error-resolver" not in {r.agent_id for r in report.runs}
    assert any("could not run" in e for e in report.escalations)


def test_resolver_already_in_plan_still_remediates(registry, tmp_path):
    check = (f"{PY} -c \"import pathlib,sys; "
             f"sys.exit(0 if pathlib.Path('fixed.txt').exists() else 1)\"")
    rounds = {"n": 0}

    def resolver(task):
        rounds["n"] += 1
        return [change("fixed.txt", "yes")] if rounds["n"] == 2 else []

    executor = Editing({"python-developer": [change("notes.py", "code")],
                        "build-error-resolver": resolver})
    request = FIX + " The build fails with an error; fix the build error."
    report = build(registry, executor, tmp_path, test_command=check).run(request)
    assert rounds["n"] == 2, "planned resolver ran, then a fresh remediation run"
    assert report.test_runs[-1].passed


def test_py_alias_and_shims(monkeypatch):
    from sati import testing
    assert testing._arguments("py -m pytest -q")[0] == sys.executable
    monkeypatch.setattr(testing.shutil, "which", lambda name: f"C:/bin/{name}.cmd")
    assert testing._arguments("npm test") == ["C:/bin/npm.cmd", "test"]
    assert testing._arguments("py -3 -m pytest")[0] == "C:/bin/py.cmd"


def test_timeout_is_reported(tmp_path):
    result = run_tests(f"{PY} -c \"import time; time.sleep(30)\"", tmp_path, timeout=1)
    assert not result.passed and result.launched and "timed out" in result.output_tail
