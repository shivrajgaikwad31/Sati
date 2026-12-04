"""Per-run agent usage and the routing table built from it (agent review, item 8)."""

import pytest

from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.cli import main
from sati.executors import DryRunExecutor
from sati.models import ExecutionResult, FileChange, Finding, OperatingMode
from sati.orchestrator import MasterOrchestrator
from sati.registry import AgentRegistry
from sati.reporting import report_summary
from sati.services import PlatformServices

FIX = "Add a count_by_tag() method to NoteStore in notes.py. Add a unit test."


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


class Editing(DryRunExecutor):
    edits_enabled = True


def change(path):
    return FileChange(path, "added", b"x", None)


def run(registry, script, root, state=None):
    services = PlatformServices.create(project_root=root, state_dir=state, backoff_base=0.0,
                                       use_cache=False)
    return MasterOrchestrator(registry, HeuristicAnalyzer(registry), Editing(script),
                              ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()),
                              services=services).run(FIX)


SCRIPT = {
    "python-developer": ExecutionResult("done", "ok", changes=(change("notes.py"),),
                                        additional_expertise=("Quantum notes specialist",)),
    "code-review-agent": ExecutionResult("reviewed", "review", findings=(
        Finding("low", "notes.py", 2, "long line", "wrap it"),)),
}


def test_each_agent_gets_a_usage_row(registry, tmp_path):
    summary = report_summary(run(registry, SCRIPT, tmp_path))
    rows = {row["agent_id"]: row for row in summary["usage"]}
    assert rows["python-developer"]["files_changed"] == 1
    assert rows["python-developer"]["added_mid_run"] is False
    assert rows["code-review-agent"]["findings"] == 1
    assert rows["code-review-agent"]["criteria_checked"] == 0
    assert rows["requirements-analyst"]["state"] == "COMPLETED"
    assert "Quantum notes specialist" in summary["unmatched_expertise"]


def test_routing_table_adds_up_runs(registry, tmp_path):
    from sati.journal import RunJournal
    from sati.usage import routing_table

    state = tmp_path / "state"
    for n in range(2):
        run(registry, SCRIPT, tmp_path / f"p{n}", state)
    table, unmatched = routing_table(RunJournal(state).history(10))
    dev = table["python-developer"]
    assert dev["runs"] == 2 and dev["completed"] == 2 and dev["with_changes"] == 2
    assert table["code-review-agent"]["with_findings"] == 2
    assert unmatched == {"Quantum notes specialist": 2}


def test_history_routing_command(registry, tmp_path, capsys):
    state = tmp_path / "state"
    run(registry, SCRIPT, tmp_path / "p", state)
    assert main(["history", "--routing", "--state-dir", str(state)]) == 0
    out = capsys.readouterr().out
    assert "python-developer" in out and "changed files" in out
    assert "Quantum notes specialist" in out


# ------------------------------------------------- remits in the analyzer prompt
def test_analyzer_sees_what_agents_with_a_remit_do(registry):
    from sati.contract import analyzer_system_prompt

    lines = {line.split(" | ")[0]: line for line in analyzer_system_prompt(registry).splitlines()
             if " | " in line}
    assert "does: Review the changed code for correctness" in lines["code-review-agent"]
    assert "does:" not in lines["docker-agent"]  # a domain default does not tell agents apart
    assert len(lines["code-review-agent"]) < 400  # first sentence only


def test_cached_plans_expire_when_a_remit_changes(registry, monkeypatch):
    from sati import remits
    from sati.allocation import catalog_fingerprint

    before = catalog_fingerprint(registry)
    monkeypatch.setitem(remits.REMITS, "code-review-agent", "Something else entirely.")
    assert catalog_fingerprint(registry) != before
