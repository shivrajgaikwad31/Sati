"""Unit tests: registry, lifecycle, analyzer, planner, approval, resources."""

import pytest

from sati.analyzer import AnalysisError, HeuristicAnalyzer, tokenize
from sati.approval import IRREVERSIBLE_ACTIONS, ApprovalGate, ConsoleApprover, DenyAllApprover
from sati.lifecycle import IllegalTransitionError, transition
from sati.models import (
    AgentRun,
    AgentState,
    Complexity,
    OperatingMode,
    Phase,
    SensitiveAction,
)
from sati.planner import build_plan, format_plan
from sati.registry import AgentRegistry, RegistryError
from sati.resources import ResourceManager

S = AgentState


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


@pytest.fixture(scope="module")
def analyzer(registry):
    return HeuristicAnalyzer(registry)


# ------------------------------------------------------------------ registry
def test_registry_holds_exactly_205_unique_agents(registry):
    assert len(registry) == 205
    assert len({s.agent_id for s in registry.all()}) == 205


def test_registry_is_read_only(registry):
    with pytest.raises(TypeError):
        registry._specs["x"] = None  # noqa: SLF001 - verifying immutability


def test_registry_rejects_duplicates_and_wrong_counts(registry):
    spec = registry.get("docker-agent")
    with pytest.raises(RegistryError, match="duplicate"):
        AgentRegistry([spec, spec])
    with pytest.raises(RegistryError, match="expected 2"):
        AgentRegistry([spec], expected_count=2)
    with pytest.raises(RegistryError, match="unknown"):
        registry.get("nope")


# ----------------------------------------------------------------- lifecycle
def test_happy_path_transitions_record_history_without_mutation():
    run = AgentRun("a")
    path = [S.SELECTED, S.QUEUED, S.ACTIVE, S.REVIEW, S.COMPLETED]
    current = run
    for state in path:
        current = transition(current, state)
    assert run.state == S.INACTIVE  # original untouched
    assert current.history == (S.INACTIVE, *path)
    assert current.attempts == 1


@pytest.mark.parametrize("start,target", [
    (S.INACTIVE, S.ACTIVE), (S.SELECTED, S.COMPLETED), (S.COMPLETED, S.QUEUED),
    (S.STOPPED, S.QUEUED), (S.QUEUED, S.REVIEW),
])
def test_illegal_transitions_raise(start, target):
    with pytest.raises(IllegalTransitionError):
        transition(AgentRun("a", state=start), target)


def test_failed_task_can_be_requeued():
    run = transition(AgentRun("a", state=S.FAILED), S.QUEUED)
    assert run.state == S.QUEUED


# ------------------------------------------------------------------ analyzer
def test_spec_example_selects_exactly_the_needed_agents(analyzer):
    a = analyzer.analyze("Add Google authentication to my existing React and FastAPI application.")
    assert set(a.selected_ids) == {
        "requirements-analyst", "software-architect", "frontend-developer",
        "backend-developer", "authentication-authorisation-agent", "api-security-agent",
        "unit-testing-agent", "integration-testing-agent", "code-review-agent",
    }
    assert a.complexity == Complexity.MEDIUM
    assert a.technologies == ("fastapi", "react")


def test_unrelated_specialists_stay_unselected(analyzer):
    ids = set(analyzer.analyze("Add Google login to my React and FastAPI app").selected_ids)
    assert not ids & {"mobile-app-developer", "kubernetes-agent", "data-pipeline-agent",
                      "competitor-analyst", "mlops-agent"}


def test_distinct_devops_roles_are_all_kept(analyzer):
    ids = set(analyzer.analyze("Containerise the service with Docker and deploy").selected_ids)
    assert {"docker-agent", "cloud-deployment-agent"} <= ids


def test_framework_specialist_wins_when_strongly_matched(analyzer):
    ids = set(analyzer.analyze("Fix the Vue component that uses Pinia and Nuxt").selected_ids)
    assert "vue-developer" in ids and "frontend-developer" not in ids


def test_new_application_gets_full_stage_pipeline(analyzer, registry):
    a = analyzer.analyze("Build a new web application for booking yoga classes")
    assert a.complexity == Complexity.HIGH
    phases = {registry.get(i).phase for i in a.selected_ids}
    assert phases == {Phase.DISCOVERY, Phase.DESIGN, Phase.BUILD, Phase.VERIFY, Phase.RELEASE}


def test_empty_request_is_rejected(analyzer):
    with pytest.raises(AnalysisError):
        analyzer.analyze("   ")


def test_unmatched_change_request_still_gets_an_implementer(analyzer):
    # Round-3 review: unmatched requests used to plan nothing and exit 0.
    a = analyzer.analyze("zzzz qqqq")
    assert "feature-implementer" in a.selected_ids
    assert {"unit-testing-agent", "code-review-agent"} <= set(a.selected_ids)


def test_tokenize_adds_synonyms_and_bigrams():
    tokens = tokenize("Google Authentication")
    assert {"auth", "authentication", "google-auth"} <= tokens


def test_match_expertise_prefers_specialists(analyzer):
    assert analyzer.match_expertise("docker-agent") == "docker-agent"
    assert analyzer.match_expertise("database migration") == "data-migration-agent"
    assert analyzer.match_expertise("xyzzy") is None


def test_agent_prompt_names_the_runtime_and_resource_rule(registry):
    # wf2 live rerun 2: agents wrote tests that left SQLite connections open, which
    # fails on Windows; they were never told which OS the tests run on.
    import platform

    from sati.executors import AgentTask
    from sati.prompts import agent_user_prompt

    task = AgentTask(registry.get("backend-developer"), "r", "o", (), (), "claude-sonnet-5-5")
    prompt = agent_user_prompt(task)
    assert f"Runtime: {platform.system()}" in prompt
    assert "close files and database connections" in prompt


@pytest.mark.parametrize("need, expected", [
    # Verbatim round-2 requests that the trigger-only scorer left unmatched.
    ("Backend Developer: fix suspected defects 1-3 in api.py", "backend-developer"),
    ("Frontend Developer: confirm index.html runtime behaviour against api.py in a browser "
     "or E2E test", "frontend-developer"),
    ("Python development (fix the paginate and search_notes defects)", "python-developer"),
    ("Secrets management / DevOps (key rotation with billing provider, git history purge, "
     "CI secret scanning)", "secrets-manager"),
    ("Technical writing (finish docs/notes_service.md and the user guide)", "technical-writer"),
    ("Security reviewer: rotate the exposed API key and remove it from source",
     "appsec-reviewer"),
])
def test_match_expertise_reads_the_leading_role(analyzer, need, expected):
    assert analyzer.match_expertise(need) == expected


@pytest.mark.parametrize("need", [
    # Two agents fit equally well: report it instead of guessing one.
    "Test execution/QA to run and verify the suite",
    "QA engineer to run the unittest suite and a browser smoke test",  # qa-manager/qa-analyst
    "DevOps/CI (secret scanning, secrets-manager injection)",  # devops/ci-cd engineer
])
def test_match_expertise_still_refuses_a_real_tie(analyzer, need):
    assert analyzer.match_expertise(need) is None


# ------------------------------------------------------------------- planner
def test_plan_orders_stages_by_phase_and_splits_by_parallelism(analyzer, registry):
    analysis = analyzer.analyze("Add Google authentication to my React and FastAPI app")
    plan = build_plan(registry, analysis, max_parallel=2)
    phases = [s.phase for s in plan.stages]
    assert phases == sorted(phases)
    assert all(len(s.agent_ids) <= 2 for s in plan.stages)
    assert plan.not_required_count == 205 - len(analysis.selections)
    assert "stay INACTIVE" in format_plan(registry, plan)


def test_plan_rejects_zero_parallelism(analyzer, registry):
    with pytest.raises(ValueError):
        build_plan(registry, analyzer.analyze("add react page"), max_parallel=0)


# ------------------------------------------------------------------ approval
def test_review_mode_denies_without_human():
    gate = ApprovalGate(OperatingMode.REVIEW, DenyAllApprover())
    allowed, why = gate.check("x", (SensitiveAction.FILE_DELETION,), "ctx")
    assert not allowed and "file_deletion" in why


def test_no_sensitive_actions_needs_no_approval():
    assert ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()).check("x", (), "") == (True, "")


def test_auto_mode_allows_and_records_reversible_actions():
    allowed, why = ApprovalGate(OperatingMode.AUTO, DenyAllApprover()).check(
        "x", (SensitiveAction.FILE_DELETION,), "")
    assert allowed and "auto-approved" in why


@pytest.mark.parametrize("action", sorted(IRREVERSIBLE_ACTIONS, key=lambda a: a.value))
def test_auto_mode_still_asks_for_irreversible_actions(action):
    # Round-3 review: AUTO approved production deployment without asking.
    allowed, why = ApprovalGate(OperatingMode.AUTO, DenyAllApprover()).check("x", (action,), "")
    assert not allowed and action.value in why


def test_auto_mode_still_asks_before_changing_execution_config():
    # The Master runs the test command unsandboxed: changed test config is code it runs.
    gate = ApprovalGate(OperatingMode.AUTO, DenyAllApprover())
    assert not gate.check("x", (SensitiveAction.EXECUTION_CONFIG_CHANGE,), "")[0]


def test_sandbox_gate_may_waive_irreversible_check():
    gate = ApprovalGate(OperatingMode.AUTO, DenyAllApprover(), always_ask=frozenset())
    assert gate.check("x", (SensitiveAction.PRODUCTION_DEPLOYMENT,), "")[0]


@pytest.mark.parametrize("answer,expected", [("y", True), ("YES", True), ("", False), ("n", False)])
def test_console_approver(answer, expected):
    approver = ConsoleApprover(ask=lambda _prompt: answer)
    assert approver.approve("x", SensitiveAction.SECURITY_DECISION, "ctx") is expected


# ----------------------------------------------------------------- resources
def test_resource_manager_tracks_budget():
    rm = ResourceManager(token_budget=100)
    rm.record(60, 30)
    assert rm.used == 90 and not rm.exhausted
    rm.record(5, 5)
    assert rm.exhausted


@pytest.mark.parametrize("kwargs", [{"max_concurrency": 0}, {"token_budget": 0}])
def test_resource_manager_validates(kwargs):
    with pytest.raises(ValueError):
        ResourceManager(**kwargs)


def test_every_registered_agent_is_selectable_from_its_own_keywords(registry, analyzer):
    # Audit finding: "tests" -> "testing" normalisation hid integration-tests / ci-tests.
    for spec in registry.all():
        words = " ".join(t.replace("-", " ") for t in sorted(spec.triggers) if t != "new-app")
        assert spec.agent_id in analyzer.analyze(f"Please help with {words}").selected_ids, \
            spec.agent_id


def test_original_156_agents_are_preserved_and_49_roles_added(registry):
    from sati.catalog import ADDED_ROLES, CATALOG

    original = [e[0] for _, (_, _, entries) in CATALOG.items() for e in entries]
    added = [e[0] for entries in ADDED_ROLES.values() for e in entries]
    assert len(original) == 156 and len(added) == 49
    assert not set(original) & set(added)
    assert all(a in registry for a in original + added)
    # The multi-agent specialist is an ordinary BUILD specialist, not a second Master.
    assert registry.get("multi-agent-systems-engineer").phase.name == "BUILD"


@pytest.mark.parametrize("request_text,expected,unexpected", [
    # Round-1 workflow findings: wrong or missing specialists.
    ("Add a count_by_tag() method to NoteStore in notes.py. Add a unit test.",
     {"python-developer", "unit-testing-agent", "code-review-agent"},
     {"software-architect", "frontend-developer"}),
    ("Bug: paginate() in pagination.py returns one item too many. Find the root cause and fix it.",
     {"python-developer", "root-cause-analyst"}, {"frontend-developer"}),
    ("Write technical documentation and a short user guide for notes_service.py.",
     {"documentation-agent", "user-manual-writer"},
     {"user-researcher", "technical-writer", "python-developer"}),
    ("Assess notes_service.py for security vulnerabilities. Do not change any code.",
     {"appsec-reviewer"}, {"python-developer", "unit-testing-agent"}),
    ("Design the UI for filtering notes by tag", {"ui-ux-designer"},
     {"system-designer", "frontend-developer", "software-architect"}),
])
def test_selection_regressions(analyzer, request_text, expected, unexpected):
    ids = set(analyzer.analyze(request_text).selected_ids)
    assert expected <= ids and not ids & unexpected, ids

