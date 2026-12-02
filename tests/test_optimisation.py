"""Tests for the token-optimisation services and their orchestrator integration."""

import json
from types import SimpleNamespace

import pytest

from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.benchmark import run_benchmark
from sati.budget import HeuristicTokenCounter, TokenBudgetManager
from sati.cache import ResultCache, cache_key
from sati.cli import main
from sati.communication import CommunicationOptimiser
from sati.context import ContextManager, FileIndex
from sati.execution import ExecutionController
from sati.executors import DryRunExecutor, ExecutionError
from sati.models import (
    AgentState,
    Complexity,
    ExecutionResult,
    OperatingMode,
    SensitiveAction,
)
from sati.monitoring import UsageMonitor
from sati.orchestrator import MasterOrchestrator
from sati.registry import AgentRegistry
from sati.resources import ResourceManager
from sati.routing import ModelRouter, RoutingError
from sati.services import PlatformServices

S = AgentState
AUTH = "Add Google authentication to my existing React and FastAPI application."


@pytest.fixture(scope="module")
def registry():
    return AgentRegistry.default()


class Approver:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    def approve(self, agent_id, action, context):
        self.asked.append((agent_id, action))
        return self.answer


class Recorder:
    """Executor that records tasks and returns a fixed result."""

    name = "recorder"

    def __init__(self, result=None, tokens=(1000, 500)):
        self.tasks = []
        self._result = result
        self._tokens = tokens

    def execute(self, task):
        self.tasks.append(task)
        if self._result is not None:
            return self._result
        return ExecutionResult(f"{task.spec.name} done", "ok",
                               input_tokens=self._tokens[0], output_tokens=self._tokens[1])


def orchestrator(registry, executor=None, *, approver=None, mode=OperatingMode.REVIEW,
                 services=None, resources=None, **kw):
    services = services or PlatformServices.create(resources, backoff_base=0.0)
    return MasterOrchestrator(registry, HeuristicAnalyzer(registry), executor or Recorder(),
                              ApprovalGate(mode, approver or DenyAllApprover()),
                              services=services, **kw)


def run_of(report, agent_id):
    return next(r for r in report.runs if r.agent_id == agent_id)


# ------------------------------------------------------------- budget
def test_reserve_protects_essential_checks():
    b = TokenBudgetManager(10_000, reserve_ratio=0.5)
    assert b.request("docs", 1_000, 5_000, essential=False) is None  # would eat the reserve
    grant = b.request("tests", 1_000, 5_000, essential=True)
    assert grant is not None and grant.max_output_tokens >= 5_000
    b.settle(grant, 4_000, cost_usd=0.5)
    assert b.used == 4_000 and b.spent_usd == 0.5 and b.remaining == 6_000


def test_override_grants_beyond_budget_and_caps_output():
    b = TokenBudgetManager(1_000, reserve_ratio=0.0)
    assert b.request("a", 900, 500, essential=True) is None
    assert b.request("a", 900, 500, essential=True, override=True) is not None
    grant = TokenBudgetManager(10_000, 0.0).request("a", 1_000, 2_000, essential=False)
    assert grant.max_output_tokens == 9_000  # hard cap = remaining headroom


def test_spend_limit_and_validation():
    b = TokenBudgetManager(1_000, spend_limit_usd=1.0)
    b.record(10, 10, cost_usd=0.9)
    assert b.would_exceed_spend(0.2) and not b.would_exceed_spend(0.05)
    for kwargs in ({"total_tokens": 0}, {"total_tokens": 10, "reserve_ratio": 1.0},
                   {"total_tokens": 10, "spend_limit_usd": 0}):
        with pytest.raises(ValueError):
            TokenBudgetManager(**kwargs)


def test_heuristic_counter_is_conservative():
    assert HeuristicTokenCounter().count("a" * 35, "b" * 35, "m") == 20


# ------------------------------------------------------------- routing
def test_router_respects_tiers_and_downgrades_only_safe_work(registry):
    r = ModelRouter()
    assert r.route(registry.get("software-architect"), Complexity.LOW).profile.rank == 3
    assert r.route(registry.get("release-manager"), Complexity.LOW).profile.rank == 1
    # essential and coding agents are never downgraded
    assert r.route(registry.get("unit-testing-agent"), Complexity.LOW).profile.rank == 2
    assert r.route(registry.get("backend-developer"), Complexity.LOW).profile.rank == 2
    assert r.route(registry.get("release-manager"), Complexity.MEDIUM).profile.rank == 2


def test_router_escalates_on_retry_and_skips_unavailable(registry):
    r = ModelRouter()
    retry = r.route(registry.get("backend-developer"), Complexity.MEDIUM, attempt=2)
    assert retry.profile.model == "claude-opus-5-5" and "escalated" in retry.reason
    r.restrict_to({"claude-opus-5-5"})
    light = r.route(registry.get("changelog-writer"), Complexity.MEDIUM)
    assert light.profile.model == "claude-opus-5-5" and "unavailable" in light.reason
    with pytest.raises(RoutingError):
        ModelRouter().restrict_to(set())
    static = ModelRouter(adaptive=False)
    assert static.route(registry.get("release-manager"), Complexity.LOW).profile.rank == 2


def test_profile_cost():
    p = ModelRouter().profile("claude-sonnet-5-5")
    assert p.cost(1_000_000, 100_000, cache_read=1_000_000) == pytest.approx(2.0 + 1.0 + 0.1)
    with pytest.raises(RoutingError):
        ModelRouter().profile("nope")


# ------------------------------------------------------- communication
def test_digest_cuts_at_sentence_and_merges_duplicates():
    c = CommunicationOptimiser(digest_chars=60)
    digest = c.digest("First finding is here.   Second finding follows. " + "x" * 100)
    assert digest == "First finding is here. Second finding follows. [...]"
    merged = c.condense([("A", "Same result."), ("B", "same   result."), ("C", "Other.")])
    assert merged == (("A, B", "Same result."), ("C", "Other."))
    with pytest.raises(ValueError):
        CommunicationOptimiser(10)


# ------------------------------------------------------------- context
def test_context_relevance_and_file_retrieval(registry, tmp_path):
    (tmp_path / "auth.py").write_text("import x\n\ndef google_login():\n    return 'oauth'\n")
    (tmp_path / "unrelated.md").write_text("nothing here")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "auth.js").write_text("google")
    ctx = ContextManager(file_index=FileIndex(tmp_path))
    done = [(registry.get("requirements-analyst"), ExecutionResult("reqs", "d")),
            (registry.get("backend-developer"), ExecutionResult("api built", "d"))]
    review = ctx.build(registry.get("code-review-agent"), frozenset({"google", "auth"}), done)
    assert [name for name, _ in review.upstream] == ["Backend Developer"]
    assert [p for p, _ in review.files] == ["auth.py"]
    design = ctx.build(registry.get("software-architect"), frozenset({"google"}), done)
    assert design.files == ()  # files only for coding and verification work
    (tmp_path / "auth.py").write_text("def google_login():\n    return 'changed'\n")
    changed = ctx.build(registry.get("code-review-agent"), frozenset({"google", "auth"}), done)
    assert changed.fingerprint != review.fingerprint


def test_decisions_persist_across_runs(registry, tmp_path):
    path = tmp_path / "knowledge.json"
    first = ContextManager(knowledge_path=path)
    first.remember(registry.get("software-architect"), ExecutionResult("Use OAuth PKCE.", "d"))
    first.remember(registry.get("frontend-developer"), ExecutionResult("not a decision", "d"))
    second = ContextManager(knowledge_path=path)
    built = second.build(registry.get("backend-developer"), frozenset(), [])
    assert built.decisions == ("Software Architect: Use OAuth PKCE.",)
    path.write_text("{broken")
    assert ContextManager(knowledge_path=path).decisions == ()


# --------------------------------------------------------------- cache
def test_cache_hits_expiry_and_persistence(tmp_path):
    now = [1000.0]
    path = tmp_path / "cache.json"
    cache = ResultCache(path, ttl_seconds=60, clock=lambda: now[0])
    key = cache_key(agent="a", context="x")
    assert key != cache_key(agent="a", context="y")
    cache.put(key, {"v": 1}, model="m", tokens=10, cost_usd=0.1)
    assert ResultCache(path, clock=lambda: now[0]).get(key).payload == {"v": 1}
    now[0] += 61
    assert cache.get(key) is None and cache.hits == 0 and cache.misses == 1
    path.write_text("not json")
    assert len(ResultCache(path)) == 0
    with pytest.raises(ValueError):
        ResultCache(ttl_seconds=0)


# ----------------------------------------------------------- execution
def test_controller_limits_calls_and_backs_off():
    slept = []
    c = ExecutionController(2, max_model_calls=3, backoff_base=1.0, backoff_cap=3.0,
                            sleep=slept.append)
    out = c.run({"a": lambda: 1, "b": lambda: 2, "c": lambda: (_ for _ in ()).throw(KeyError())})
    assert out["a"][0] == 1 and isinstance(out["c"][0], KeyError)
    assert c.calls_remaining == 0 and 1 <= c.peak_concurrency <= 2
    with pytest.raises(RuntimeError):
        c.run({"d": lambda: 1})
    assert [c.backoff(n) for n in (1, 2, 3)] == [1.0, 2.0, 3.0] and slept == [1.0, 2.0, 3.0]
    with pytest.raises(ValueError):
        ExecutionController(0)


def test_monitor_summary():
    m = UsageMonitor("p")
    m.record_call("a", "anthropic", "claude-sonnet-5-5", input_tokens=10, output_tokens=5,
                  cache_read=2, cache_write=1, cost_usd=0.5, baseline_cost_usd=1.0,
                  seconds=1.5, failed=False)
    m.record_cache_hit("a", 100, 0.2)
    m.record_retry("a")
    s = m.summary(cache_hit_rate=0.5)
    assert s["totals"]["calls"] == 1 and s["totals"]["retries"] == 1
    assert s["savings"] == {"tokens_from_cache": 100, "usd_from_cache": 0.2,
                            "usd_from_routing": 0.5}
    assert s["per_model"]["anthropic/claude-sonnet-5-5"]["input_tokens"] == 13


# --------------------------------------------------- orchestrator wiring
def test_identical_rerun_is_served_from_cache(registry):
    services = PlatformServices.create(backoff_base=0.0)
    first_exec = Recorder()
    first = orchestrator(registry, first_exec, services=services).run(AUTH)
    # Run 1 recorded an architecture decision. Run 2's agents see it, so their
    # inputs changed and they are correctly *not* served stale results.
    second_exec = Recorder()
    orchestrator(registry, second_exec, services=services).run(AUTH)
    assert second_exec.tasks, "new decision records must invalidate cached results"
    third_exec = Recorder()
    third = orchestrator(registry, third_exec, services=services).run(AUTH)
    assert first.succeeded and third.succeeded and len(first_exec.tasks) == 9
    assert third_exec.tasks == [] and third.total_input_tokens == 0
    assert all(r.result.from_cache for r in third.runs)
    assert services.monitor.saved_tokens == 9 * 1500


def test_changed_input_invalidates_cache(registry):
    services = PlatformServices.create(backoff_base=0.0)
    orchestrator(registry, services=services).run(AUTH)
    again = Recorder()
    orchestrator(registry, again, services=services).run(AUTH + " Use PKCE.")
    assert len(again.tasks) == 9  # different request: no stale reuse


def test_cached_sensitive_result_still_needs_approval(registry):
    risky = ExecutionResult("drop column", "sql",
                            sensitive_actions=(SensitiveAction.DESTRUCTIVE_DB_OPERATION,))
    services = PlatformServices.create(backoff_base=0.0)
    for _ in range(2):  # second run settles the decision records, so inputs are stable
        orchestrator(registry, Recorder(risky), services=services,
                     approver=Approver(True)).run(AUTH)
    denied = orchestrator(registry, Recorder(), services=services).run(AUTH)
    # First stage has identical context, so it is a cache hit - yet approval is re-asked.
    first = run_of(denied, "requirements-analyst")
    assert first.result.from_cache and first.state == S.STOPPED


def test_reserve_keeps_essential_checks_running(registry):
    from sati.benchmark import SimulatedExecutor  # bills realistic prompt sizes

    # Calibrated to prompt size: 45K before the round-3 remits made prompts longer.
    resources = ResourceManager(token_budget=55_000, reserve_ratio=0.8)
    report = orchestrator(registry, SimulatedExecutor(), resources=resources).run(AUTH)
    essential = {"requirements-analyst", "authentication-authorisation-agent",
                 "api-security-agent", "unit-testing-agent", "integration-testing-agent",
                 "code-review-agent"}
    assert all(run_of(report, a).state == S.COMPLETED for a in essential)
    gave_way = [r for r in report.runs if r.state == S.STOPPED]
    assert gave_way and all(r.agent_id not in essential for r in gave_way)
    assert all("kept for essential checks" in r.error for r in gave_way)
    assert report.escalations == ()


def test_essential_overrun_needs_human_approval(registry):
    resources = ResourceManager(token_budget=6_000, reserve_ratio=0.0)
    denied = orchestrator(registry, resources=resources).run(AUTH)
    assert any("essential check not run" in e for e in denied.escalations)
    approver = Approver(True)
    resources = ResourceManager(token_budget=6_000, reserve_ratio=0.0)
    allowed = orchestrator(registry, resources=resources, approver=approver).run(AUTH)
    asked = {a for a, action in approver.asked if action == SensitiveAction.BUDGET_OVERRUN}
    assert asked and all(run_of(allowed, a).state == S.COMPLETED for a in asked)


def test_spend_limit_requires_approval(registry):
    resources = ResourceManager(spend_limit_usd=0.0001)
    report = orchestrator(registry, resources=resources).run(AUTH)
    assert all(r.state == S.STOPPED for r in report.runs)
    assert any("spend limit" in e for e in report.escalations)


def test_model_call_limit_stops_and_escalates(registry):
    resources = ResourceManager(max_model_calls=2, max_concurrency=1)
    report = orchestrator(registry, resources=resources).run(AUTH)
    completed = [r for r in report.runs if r.state == S.COMPLETED]
    assert len(completed) == 2
    assert any("model call limit" in e for e in report.escalations)


def test_retry_escalates_model_and_repeated_failure_is_escalated(registry):
    seen = []

    class Failing(Recorder):
        def execute(self, task):
            if task.spec.agent_id == "backend-developer":
                seen.append(task.model)
                raise ExecutionError("same error")
            return super().execute(task)

    report = orchestrator(registry, Failing(), max_attempts=3).run(AUTH)
    assert seen == ["claude-sonnet-5-5", "claude-opus-5-5"]  # stopped before a 3rd try
    assert any("repeated identical failure" in e for e in report.escalations)


def test_tasks_carry_grant_cap_and_relevant_context(registry):
    executor = Recorder()
    orchestrator(registry, executor).run(AUTH)
    review = next(t for t in executor.tasks if t.spec.agent_id == "code-review-agent")
    names = {name for name, _ in review.upstream}
    assert "Requirements Analyst" not in names and "Backend Developer" in names
    assert 0 < review.max_output_tokens <= 32_000


def test_analysis_is_cached_for_paid_analyzers(registry):
    calls = []

    class PaidAnalyzer(HeuristicAnalyzer):
        name = "paid"

        def analyze(self, request):
            calls.append(request)
            return super().analyze(request)

    services = PlatformServices.create(backoff_base=0.0)
    orch = MasterOrchestrator(registry, PaidAnalyzer(registry), DryRunExecutor(),
                              ApprovalGate(OperatingMode.REVIEW, DenyAllApprover()),
                              services=services)
    orch.plan(AUTH)
    plan = orch.plan(AUTH)
    assert len(calls) == 1 and "served from cache" in plan.analysis.notes


def test_plan_estimate(registry):
    orch = orchestrator(registry)
    estimate = orch.estimate(orch.plan(AUTH))
    assert set(estimate.per_agent) == set(orch.plan(AUTH).agent_ids)
    assert estimate.tokens > 0 and estimate.cost_usd > 0


# -------------------------------------------------------------- Claude
def _message(payload, cache_read=0):
    return SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=json.dumps(payload))],
        usage=SimpleNamespace(input_tokens=100, output_tokens=50,
                              cache_read_input_tokens=cache_read, cache_creation_input_tokens=0))


def test_claude_executor_uses_grant_and_counts_cache_tokens(registry):
    from dataclasses import replace

    from sati import claude as claude_mod
    from sati.executors import AgentTask

    calls = []

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return _message({"summary": "s", "deliverable": "d", "status": "completed",
                             "sensitive_actions": [], "additional_expertise": []}, 900)

    client = SimpleNamespace(messages=SimpleNamespace(
        stream=lambda **kw: calls.append(kw) or Stream()))
    task = AgentTask(registry.get("docker-agent"), "r", "o", (), (("Arch", "use k8s"),),
                     "claude-sonnet-5-5", max_output_tokens=7_000)
    result = claude_mod.ClaudeExecutor(client=client).execute(task)
    assert calls[0]["max_tokens"] == 7_000
    assert "Arch: use k8s" in calls[0]["messages"][0]["content"]
    assert result.cache_read_tokens == 900 and result.total_tokens == 1_050
    with pytest.raises(ExecutionError, match="provider"):
        claude_mod.ClaudeExecutor(client=client).execute(replace(task, provider="other"))


def test_claude_analyzer_caches_catalog_prefix(registry):
    from sati import claude as claude_mod

    calls = []
    payload = {"objective": "o", "complexity": "low", "technologies": [],
               "is_new_application": False, "selections": []}
    client = SimpleNamespace(messages=SimpleNamespace(
        create=lambda **kw: calls.append(kw) or _message(payload)))
    claude_mod.ClaudeAnalyzer(registry, client=client).analyze(AUTH)
    system = calls[0]["system"]
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert "authentication-authorisation-agent" in system[0]["text"]


def test_available_models_and_token_counter_fallback():
    from sati import claude as claude_mod

    class Missing(Exception):
        pass

    def retrieve(model):
        if model == "gone":
            raise claude_mod.anthropic.NotFoundError.__new__(claude_mod.anthropic.NotFoundError)
        return SimpleNamespace(id=model)

    def count_tokens(**kw):
        raise claude_mod.anthropic.APIConnectionError.__new__(
            claude_mod.anthropic.APIConnectionError)

    client = SimpleNamespace(models=SimpleNamespace(retrieve=retrieve),
                             messages=SimpleNamespace(count_tokens=count_tokens))
    assert claude_mod.available_models(client, ("ok", "gone")) == {"ok"}
    assert claude_mod.ClaudeTokenCounter(client).count("abc", "def", "m") == 2


# ----------------------------------------------------------------- CLI
def test_cli_dashboard_metrics_and_budget_escalation(tmp_path, capsys):
    out = tmp_path / "metrics.json"
    assert main(["run", AUTH, "--non-interactive", "--dashboard",
                 "--metrics-out", str(out), "--state-dir", str(tmp_path / "state")]) == 0
    text = capsys.readouterr().out
    assert "OPTIMISATION DASHBOARD" in text and "Estimate:" in text
    metrics = json.loads(out.read_text())
    assert metrics["model_calls"] == 9 and metrics["audit_log"]
    assert (tmp_path / "state" / "cache.json").exists()
    assert main(["run", AUTH, "--non-interactive", "--token-budget", "1000"]) == 3


def test_benchmark_shows_savings_without_losing_agents():
    for _, before, cold, warm in run_benchmark():
        assert cold.input_tokens <= before.input_tokens
        assert cold.agents_completed == before.agents_completed
        assert warm.tokens == 0


# ------------------------------------------------ review-fix regressions
def test_call_limit_is_counted_within_a_parallel_batch(registry):
    resources = ResourceManager(max_model_calls=2, max_concurrency=4)
    report = orchestrator(registry, resources=resources).run(AUTH)  # must not crash
    assert sum(r.state == S.COMPLETED for r in report.runs) == 2
    assert all(r.state in (S.COMPLETED, S.STOPPED) for r in report.runs)
    assert resources.budget._outstanding == 0  # every grant released


def test_controller_crash_releases_grants_and_fails_agents(registry):
    services = PlatformServices.create(backoff_base=0.0)

    def boom(jobs):
        raise RuntimeError("pool died")

    services.controller.run = boom
    report = orchestrator(registry, services=services).run(AUTH)
    assert all(r.state == S.STOPPED for r in report.runs)
    assert services.resources.budget._outstanding == 0
    assert any(e.startswith("requirements-analyst: repeated identical failure")
               for e in report.escalations)


def test_essential_out_of_retries_is_escalated(registry):
    calls = {"n": 0}

    class Flaky(Recorder):
        def execute(self, task):
            if task.spec.agent_id == "unit-testing-agent":
                calls["n"] += 1
                raise ExecutionError(f"failure {calls['n']}")  # different each time
            return super().execute(task)

    report = orchestrator(registry, Flaky()).run(AUTH)
    assert run_of(report, "unit-testing-agent").state == S.STOPPED
    assert any(e.startswith("unit-testing-agent: essential check not completed")
               for e in report.escalations)


def test_spend_limit_counts_in_flight_calls_and_approval_is_per_overrun():
    b = TokenBudgetManager(1_000_000, spend_limit_usd=1.0)
    first = b.request("a", 10, 10, essential=True, estimated_cost_usd=0.6)
    assert first is not None and b.would_exceed_spend(0.6)  # in-flight cost counts
    b.raise_spend_limit(0.6)
    assert not b.would_exceed_spend(0.6) and b.would_exceed_spend(0.7)
    b.settle(first, 20, cost_usd=0.6)
    assert b.spent_usd == 0.6


def test_spend_overrun_asks_again_for_each_agent(registry):
    approved = []

    class Counting(Approver):
        def approve(self, agent_id, action, context):
            approved.append(agent_id)
            return True

    resources = ResourceManager(spend_limit_usd=0.0001)
    report = orchestrator(registry, resources=resources, approver=Counting()).run(AUTH)
    # No blanket approval: several separate approvals were needed, and spend stays
    # within the original limit plus what a human approved.
    assert report.succeeded and len(approved) > 1
    assert resources.budget.spent_usd <= resources.budget.spend_limit_usd


def test_failure_without_usage_is_charged_conservatively(registry):
    class NoUsage(Recorder):
        def execute(self, task):
            if task.spec.agent_id == "requirements-analyst":
                raise RuntimeError("stream dropped")
            return super().execute(task)

    services = PlatformServices.create(backoff_base=0.0)
    orchestrator(registry, NoUsage(), services=services).run(AUTH)
    kinds = [e.kind for e in services.monitor.audit_log]
    assert kinds.count("estimated_charge") == 2  # first try and the retry
    assert services.monitor.summary()["per_agent"]["requirements-analyst"]["input_tokens"] > 0


def test_cache_key_changes_with_agent_tier(registry):
    from dataclasses import replace as dc_replace

    from sati.allocation import ResourceAllocator
    from sati.models import ModelTier

    services = PlatformServices.create()
    allocator = ResourceAllocator(registry, services, "recorder")
    analysis = HeuristicAnalyzer(registry).analyze(AUTH)
    spec = registry.get("docker-agent")
    k1 = allocator.prepare(spec, AUTH, analysis, frozenset(), [], 1).cache_key
    k2 = allocator.prepare(dc_replace(spec, tier=ModelTier.DEEP), AUTH, analysis,
                           frozenset(), [], 1).cache_key
    assert k1 != k2


def test_stopped_failed_agent_keeps_its_error(registry):
    # Audit finding: stopping a failed agent used to erase run.error.
    class Broken(Recorder):
        def execute(self, task):
            if task.spec.agent_id == "docker-agent":
                raise ExecutionError("disk full")
            return super().execute(task)

    report = orchestrator(registry, Broken(), max_attempts=1).run(
        "Containerise the service with Docker")
    run = run_of(report, "docker-agent")
    assert run.state == S.STOPPED and run.error == "disk full"
