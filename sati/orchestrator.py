"""The single Master Orchestrator Agent.

It is the only component that changes an agent's lifecycle state. Agents
(executors) receive prepared tasks and return results; they never activate,
schedule or stop themselves or each other.

Resource handling per agent, all decided here:
route model -> build relevant context -> check cache -> check call and spend
limits -> request a token grant (essential checks may use the reserve, and a
human may approve an overrun) -> execute -> book actual spend -> validate.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from functools import partial

from sati.allocation import PlanEstimate, Prepared, ResourceAllocator
from sati.analyzer import (AnalysisError, HeuristicAnalyzer, TaskAnalyzer, overlap_group,
                           tokenize)
from sati.approval import AGENT_SENSITIVITY, ApprovalGate
from sati.cache import analysis_from_dict, analysis_to_dict, cache_key
from sati.executors import Executor
from sati.lifecycle import TERMINAL_STATES, transition
from sati.models import (
    Phase,
    ActivationPlan,
    AgentRun,
    AgentSpec,
    AgentState,
    ExecutionResult,
    OrchestrationReport,
    Selection,
    SensitiveAction,
    Stage,
)
from sati.planner import build_plan
from sati.policy import is_essential
from sati.registry import AgentRegistry
from sati.resources import ResourceManager
from sati.routing import RoutingError
from sati.services import PlatformServices
from sati.testing import TestRun, run_tests
from sati import workspace

logger = logging.getLogger(__name__)
S = AgentState

DEFAULT_MAX_ATTEMPTS = 2
DEFAULT_MAX_ADDED_AGENTS = 8
# wf2 live rerun 2: the single round misdiagnosed a failure and the run ended red. A
# second round runs only while tests are still failing.
DEFAULT_REMEDIATION_ROUNDS = 2
REMEDIATION_AGENT = "build-error-resolver"  # existing agent that fixes failing builds/tests
# unittest "unexpected success(es)" and pytest strict "XPASS".
UNEXPECTED_SUCCESS = re.compile(r"unexpected success|xpass", re.IGNORECASE)
LOCKED_FILE = re.compile(r"WinError 32|being used by another process|database is locked",
                         re.IGNORECASE)


@dataclass
class _Session:
    """Mutable bookkeeping for one request, private to the orchestrator."""

    request: str
    plan: ActivationPlan
    tokens: frozenset[str] = frozenset()
    runs: dict[str, AgentRun] = field(default_factory=dict)
    events: list[str] = field(default_factory=list)
    pending: list[Stage] = field(default_factory=list)
    executed: list[Stage] = field(default_factory=list)
    added: list[Selection] = field(default_factory=list)
    prepared: dict[str, Prepared] = field(default_factory=dict)
    completed: list[tuple[AgentSpec, ExecutionResult]] = field(default_factory=list)
    last_errors: dict[str, str] = field(default_factory=dict)
    escalations: list[str] = field(default_factory=list)
    notes: list[tuple[str, str]] = field(default_factory=list)  # Master findings for agents
    files_changed: list[str] = field(default_factory=list)
    test_runs: list[TestRun] = field(default_factory=list)
    tested_changes: int = 0
    remediation_rounds: int = 0
    awaiting_retest: bool = False
    conflict_retries: dict[str, int] = field(default_factory=dict)  # not model failures
    read_only: set[str] = field(default_factory=set)  # added agents that may not edit
    undelivered: bool = False
    input_tokens: int = 0
    output_tokens: int = 0


class MasterOrchestrator:
    def __init__(
        self,
        registry: AgentRegistry,
        analyzer: TaskAnalyzer,
        executor: Executor,
        approval: ApprovalGate,
        resources: ResourceManager | None = None,
        *,
        fallback_analyzer: TaskAnalyzer | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        max_added_agents: int = DEFAULT_MAX_ADDED_AGENTS,
        max_remediation_rounds: int = DEFAULT_REMEDIATION_ROUNDS,
        services: PlatformServices | None = None,
    ):
        self.registry = registry
        self._analyzer = analyzer
        self._fallback = fallback_analyzer
        self._executor = executor
        self._approval = approval
        self.services = services or PlatformServices.create(resources)
        self.resources = self.services.resources
        self._allocator = ResourceAllocator(
            registry, self.services, executor.name,
            session_overhead_tokens=getattr(executor, "session_overhead_tokens", 0))
        self._max_attempts = max_attempts
        self._max_added = max_added_agents
        self._max_remediation = max_remediation_rounds
        self._matcher = HeuristicAnalyzer(registry)

    # ----------------------------------------------------------- planning
    def plan(self, request: str) -> ActivationPlan:
        analysis = self._cached_analysis(request)
        if analysis is None:
            try:
                analysis = self._analyzer.analyze(request)
                self._store_analysis(request, analysis)
            except AnalysisError as exc:
                if self._fallback is None:
                    raise
                logger.warning("%s analyzer failed (%s); using %s",
                               self._analyzer.name, exc, self._fallback.name)
                analysis = self._fallback.analyze(request)
                analysis = replace(analysis, notes=analysis.notes + (
                    f"{self._analyzer.name} analyzer failed: {exc}",))
        return build_plan(self.registry, analysis, self.resources.max_concurrency)

    def estimate(self, plan: ActivationPlan) -> PlanEstimate:
        return self._allocator.estimate_plan(plan)

    def _analysis_key(self, request: str) -> str | None:
        # The heuristic analyzer is free and deterministic: caching it saves nothing.
        if self.services.cache is None or self._analyzer.name == "heuristic":
            return None
        return cache_key(kind="analysis", analyzer=self._analyzer.name,
                         request=" ".join(request.lower().split()),
                         catalog=self._allocator.catalog_fingerprint)

    def _cached_analysis(self, request: str):
        key = self._analysis_key(request)
        entry = self.services.cache.get(key) if key else None
        return analysis_from_dict(entry.payload) if entry else None

    def _store_analysis(self, request: str, analysis) -> None:
        key = self._analysis_key(request)
        if key:
            self.services.cache.put(key, analysis_to_dict(analysis))

    # ---------------------------------------------------------- execution
    def run(self, request: str) -> OrchestrationReport:
        return self.execute(request, self.plan(request))

    def execute(self, request: str, plan: ActivationPlan) -> OrchestrationReport:
        session = _Session(request=request, plan=plan, tokens=tokenize(request),
                           pending=list(plan.stages))
        self.services.context.begin_run()  # agents see decisions recorded up to now
        for agent_id in plan.agent_ids:
            self._set(session, AgentRun(agent_id), S.SELECTED, "selected by Master Agent")
        while session.pending:
            stage = session.pending.pop(0)
            if self.resources.exhausted:
                self._stop_remaining(session, stage, "token budget exhausted")
                break
            self._run_stage(session, stage)
            session.executed.append(stage)
            self._reassess(session, stage)
            self._maybe_run_tests(session)
        self._check_delivery(session)
        self.services.monitor.peak_concurrency = self.services.controller.peak_concurrency
        return self._report(session)

    def _plans_code_changes(self, session: _Session) -> bool:
        return any(s.phase == Phase.BUILD for s in session.plan.stages)

    def _check_delivery(self, session: _Session) -> None:
        """Round-2 findings: say so when a build applied nothing or tests went unrun."""
        if (getattr(self._executor, "edits_enabled", False) and not session.files_changed
                and self._plans_code_changes(session)):
            session.undelivered = True
            self._escalate(session, "master-orchestrator",
                           "build request finished but no change was applied to the project")
        if not self.services.test_command:
            tests = sorted({p for p in session.files_changed if workspace.is_test_file(p)})
            if tests:
                self._escalate(session, "master-orchestrator",
                               "test files changed but no test command is configured, so "
                               "they were not run: " + ", ".join(tests))

    def _run_stage(self, session: _Session, stage: Stage) -> None:
        queued = [a for a in stage.agent_ids if self._admit(session, a)]
        while queued:
            results = self._dispatch(session, queued)
            for agent_id, (outcome, seconds) in results.items():
                self._settle(session, agent_id, outcome, seconds)
            queued = [a for a in results if self._should_retry(session, a)]
            if queued:  # one backoff per retry round, not one per failed agent
                attempts = max(session.runs[a].attempts for a in queued)
                delay = self.services.controller.backoff(attempts)
                for agent_id in queued:
                    self._set(session, session.runs[agent_id], S.QUEUED,
                              f"retrying failed task after {delay:.1f}s backoff")

    def _should_retry(self, session: _Session, agent_id: str) -> bool:
        run = session.runs[agent_id]
        if run.state != S.FAILED:
            return False
        if self.resources.exhausted:
            self._stop_failed(session, run, "token budget exhausted; no retry")
        elif session.last_errors.get(agent_id) == run.error:
            self._escalate(session, agent_id, f"repeated identical failure: {run.error}")
            self._set(session, run, S.STOPPED, "repeated failure; escalated to Master Agent",
                      error=run.error)
        elif run.attempts < self._max_attempts:
            session.last_errors[agent_id] = run.error or ""
            self.services.monitor.record_retry(agent_id)
            return True
        else:
            self._stop_failed(session, run, "out of retries")
        return False

    def _stop_failed(self, session: _Session, run: AgentRun, reason: str) -> None:
        if is_essential(self.registry.get(run.agent_id)):
            self._escalate(session, run.agent_id,
                           f"essential check not completed ({reason}): {run.error}")
        self._set(session, run, S.STOPPED, reason, error=run.error)  # keep the evidence

    def _admit(self, session: _Session, agent_id: str) -> bool:
        """Pre-activation gate: some agents need approval before they run."""
        run = session.runs[agent_id]
        actions = AGENT_SENSITIVITY.get(agent_id, ())
        allowed, why = self._approval.check(
            agent_id, actions, f"Activate {self.registry.get(agent_id).name} for: {session.request}")
        if not allowed:
            self._set(session, run, S.STOPPED, why, error=why)
            return False
        self._set(session, run, S.QUEUED, why or "dependencies satisfied")
        return True

    def _dispatch(self, session: _Session, agent_ids: list[str]) -> dict[str, tuple[object, float]]:
        """Allocate resources, then run queued agents. State changes stay on this thread."""
        outcomes: dict[str, tuple[object, float]] = {}
        jobs = {}
        for agent_id in agent_ids:
            prepared = self._allocate(session, agent_id, calls_in_batch=len(jobs))
            if prepared is None:
                continue
            session.prepared[agent_id] = prepared
            route = prepared.route
            note = ("served from valid cache entry" if prepared.cached else
                    f"executing on {route.profile.model} ({route.reason})")
            self._set(session, session.runs[agent_id], S.ACTIVE, note)
            if prepared.cached is not None:
                outcomes[agent_id] = (prepared.cached, 0.0)
            else:
                jobs[agent_id] = partial(self._executor.execute, prepared.task)
        try:
            outcomes.update(self.services.controller.run(jobs))
        except Exception as exc:  # never leave agents ACTIVE or grants outstanding
            logger.exception("execution controller failed")
            outcomes.update({a: (exc, 0.0) for a in jobs})
        return outcomes

    def _allocate(self, session: _Session, agent_id: str, calls_in_batch: int = 0
                  ) -> Prepared | None:
        """Route, build context, check cache and limits, then reserve tokens."""
        run = session.runs[agent_id]
        spec = self.registry.get(agent_id)
        essential = is_essential(spec)
        try:
            prepared = self._allocator.prepare(spec, session.request, session.plan.analysis,
                                               session.tokens, session.completed,
                                               # an edit conflict is not a model failure, so
                                               # its retry keeps the same model tier
                                               attempt=run.attempts + 1
                                               - session.conflict_retries.get(agent_id, 0),
                                               notes=tuple(session.notes),
                                               read_only=agent_id in session.read_only)
        except RoutingError as exc:
            return self._refuse(session, agent_id, f"no suitable model: {exc}", essential)
        if prepared.cached is not None:
            return prepared
        remaining = self.services.controller.calls_remaining
        if remaining is not None and remaining - calls_in_batch <= 0:
            return self._refuse(session, agent_id, "model call limit reached", essential)
        cost = prepared.estimated_cost_usd
        if self.resources.budget.would_exceed_spend(cost):
            if not self._approve_overrun(agent_id, "spend limit", cost):
                return self._refuse(session, agent_id, "spend limit reached; overrun denied",
                                    essential)
            self.resources.budget.raise_spend_limit(cost)  # approves this overrun only
        reserved = self._allocator.reserve(prepared, essential=essential)
        if reserved is not None:
            return reserved
        if not essential:
            return self._refuse(session, agent_id,
                                "token budget kept for essential checks", essential)
        if self._approve_overrun(agent_id, "token budget",
                                 prepared.estimated_cost_usd):
            return self._allocator.reserve(prepared, essential=True, override=True)
        return self._refuse(session, agent_id, "token budget insufficient; overrun denied",
                            essential)

    def _approve_overrun(self, agent_id: str, what: str, cost: float) -> bool:
        b = self.resources.budget.snapshot()
        context = (f"{what} would be exceeded for {agent_id} (estimated ${cost:.4f}; "
                   f"used {b['used_tokens']}/{b['total_tokens']} tokens, ${b['spent_usd']:.4f}"
                   f"{'' if b['spend_limit_usd'] is None else ' of $' + str(b['spend_limit_usd'])})")
        allowed, _ = self._approval.check(agent_id, (SensitiveAction.BUDGET_OVERRUN,), context)
        self.services.monitor.audit("budget_overrun", agent_id,
                                    ("approved: " if allowed else "denied: ") + context)
        return allowed

    def _refuse(self, session: _Session, agent_id: str, reason: str, essential: bool) -> None:
        if essential:
            self._escalate(session, agent_id, f"essential check not run: {reason}")
        self.services.monitor.audit("refused", agent_id, reason)
        self._set(session, session.runs[agent_id], S.STOPPED, reason, error=reason)
        return None

    def _escalate(self, session: _Session, agent_id: str, message: str) -> None:
        entry = f"{agent_id}: {message}"
        session.escalations.append(entry)
        session.events.append(f"[ESCALATION] {entry}")
        self.services.monitor.audit("escalation", agent_id, message)

    def _settle(self, session: _Session, agent_id: str, outcome: object, seconds: float) -> None:
        run = session.runs[agent_id]
        prepared = session.prepared[agent_id]
        tokens_in, tokens_out = self._allocator.settle(prepared, outcome, seconds)
        session.input_tokens += tokens_in
        session.output_tokens += tokens_out
        if isinstance(outcome, Exception):
            self._set(session, run, S.FAILED, f"error: {outcome}", error=str(outcome))
            return
        assert isinstance(outcome, ExecutionResult)
        run = self._set(session, run, S.REVIEW, "validating output", result=outcome)
        problem = self._validate(outcome)
        if problem:
            self._set(session, run, S.FAILED, problem, error=problem)
            return
        allowed, why = self._approval.check(agent_id, outcome.sensitive_actions, outcome.summary)
        if not allowed:
            self._set(session, run, S.STOPPED, why, error=why)
            return
        if outcome.changes and not self._apply_changes(session, agent_id, outcome):
            return
        self._set(session, run, S.COMPLETED, why or "output accepted")
        spec = self.registry.get(agent_id)
        session.completed.append((spec, outcome))
        self._allocator.store(prepared, outcome)
        self.services.context.remember(spec, outcome)

    # ------------------------------------------------- applying agent edits
    def _apply_changes(self, session: _Session, agent_id: str,
                       outcome: ExecutionResult) -> bool:
        """Apply an approved agent's workspace changes. False if the run ended."""
        run = session.runs[agent_id]
        root = self.services.project_root
        if root is None:
            reason = "agent produced file changes but no project root is configured"
            self._set(session, run, S.FAILED, reason, error=reason)
            return False
        for note in outcome.workspace_notes:
            self._escalate(session, agent_id, note)
        gated = (
            (SensitiveAction.FILE_DELETION,
             [c.path for c in outcome.changes if c.action == "deleted"], "Delete: "),
            # The Master runs the test command unsandboxed; hooks into it need approval.
            (SensitiveAction.EXECUTION_CONFIG_CHANGE,
             workspace.execution_config_paths(outcome.changes),
             "Change files that control test/build execution: "),
        )
        for action, paths, label in gated:
            if not paths:
                continue
            allowed, why = self._approval.check(agent_id, (action,), label + ", ".join(paths))
            if not allowed:
                self._set(session, run, S.STOPPED, why, error=why)
                return False
        try:
            clashes = workspace.conflicts(root, outcome.changes)
            if not clashes:
                applied = workspace.apply(root, outcome.changes)
        except (workspace.UnsafePathError, OSError) as exc:
            # ApplyError restores the project, so a failed apply leaves it unchanged.
            self._set(session, run, S.FAILED, str(exc), error=str(exc))
            return False
        if clashes:
            # Another agent changed these files meanwhile; retry on a fresh copy.
            reason = "edit conflict on " + ", ".join(clashes)
            session.conflict_retries[agent_id] = session.conflict_retries.get(agent_id, 0) + 1
            self._set(session, run, S.FAILED, reason, error=reason)
            return False
        session.files_changed.extend(applied)
        session.events.append(f"[APPLIED] {agent_id}: {len(applied)} file(s): "
                              + ", ".join(applied))
        self.services.monitor.audit("changes_applied", agent_id, ", ".join(applied))
        return True

    # ----------------------------------------------------- Master test runs
    def _maybe_run_tests(self, session: _Session) -> None:
        """After the last build/verify stage, run the project's tests and act on them."""
        svc = self.services
        if not svc.test_command or svc.project_root is None or not session.files_changed:
            return
        if any(s.phase in (Phase.BUILD, Phase.VERIFY) for s in session.pending):
            return  # wait until all build and verification work is done
        if not session.awaiting_retest and session.tested_changes == len(session.files_changed):
            return  # nothing changed since the last run
        result = run_tests(svc.test_command, svc.project_root)
        session.test_runs.append(result)
        session.tested_changes = len(session.files_changed)
        session.awaiting_retest = False
        verdict = "passed" if result.passed else f"FAILED (exit {result.exit_code})"
        session.events.append(f"[TESTS] {result.command}: {verdict} in {result.seconds}s")
        svc.monitor.audit("test_run", "master-orchestrator", f"{result.command}: {verdict}")
        if not result.passed:
            self._remediate(session, result)

    def _remediate(self, session: _Session, result: TestRun) -> None:
        if session.remediation_rounds >= self._max_remediation:
            self._escalate(session, "master-orchestrator",
                           f"tests still failing after {session.remediation_rounds} "
                           f"remediation round(s): {result.command}")
            return
        if not result.launched:
            # A missing or broken test command is not a code bug an agent can fix.
            self._escalate(session, "master-orchestrator",
                           f"test command could not run: {result.output_tail}")
            return
        previous = session.runs.get(REMEDIATION_AGENT)
        if previous is not None and previous.state not in TERMINAL_STATES:
            self._escalate(session, "master-orchestrator",
                           f"tests failing while {REMEDIATION_AGENT} is still scheduled: "
                           f"{result.command}")
            return
        session.remediation_rounds += 1
        session.awaiting_retest = True
        detail = f"FAILED: {result.command}\n{result.output_tail}"
        if UNEXPECTED_SUCCESS.search(result.output_tail):
            # wf2 live rerun: a known-defect test passed once another agent fixed the
            # defect; the fix is to update the test, not to break the code again.
            detail += ("\nAn unexpected success means a known defect is now fixed: "
                       "remove its expected-failure marker (unittest expectedFailure, "
                       "pytest xfail) instead of changing the code.")
        if LOCKED_FILE.search(result.output_tail):
            # wf2 live rerun 2: the resolver treated an open SQLite connection as a
            # broken temp directory.
            detail += ("\nA file is still open when it is deleted (Windows locks open "
                       "files): find the connection or handle that is still open and close "
                       "it, e.g. with a context manager or in teardown.")
        session.notes.append(("Master Orchestrator test run", detail))
        # A planned or earlier run of the resolver gets a fresh run for this round.
        self._set(session, AgentRun(REMEDIATION_AGENT), S.SELECTED,
                  "activated by the Master to fix failing tests")
        if previous is None:
            session.added.append(Selection(REMEDIATION_AGENT, "failing tests"))
        session.pending.insert(0, Stage(self.registry.get(REMEDIATION_AGENT).phase,
                                        (REMEDIATION_AGENT,)))

    @staticmethod
    def _validate(result: ExecutionResult) -> str | None:
        if result.blocked:
            return f"agent reported blocked: {result.summary}"
        if not result.summary.strip() or not result.deliverable.strip():
            return "empty summary or deliverable"
        return None

    # -------------------------------------------------------- reassessment
    def _reassess(self, session: _Session, stage: Stage) -> None:
        """Activate extra specialists that finished agents asked for."""
        new_ids: list[str] = []
        for agent_id in stage.agent_ids:
            result = session.runs[agent_id].result
            if session.runs[agent_id].state != S.COMPLETED or result is None:
                continue
            for need in result.additional_expertise:
                match = self._matcher.match_expertise(need)
                if match is None:
                    session.events.append(f"[NOTE] no registered agent for '{need}'")
                elif match not in session.runs and match not in new_ids:
                    holder = self._overlapping(session, match, new_ids)
                    if holder is not None:
                        # wf2 live rerun: python-developer beside backend-developer
                        # rewrote the same files and was stopped after two conflicts.
                        session.events.append(f"[NOTE] skipped {match}: overlaps {holder} "
                                              "already in this run")
                        continue
                    if len(session.added) >= self._max_added:
                        session.events.append(f"[NOTE] skipped {match}: added-agent limit")
                        continue
                    new_ids.append(match)
                    session.added.append(Selection(match, f"requested by {agent_id}: {need}"))
        read_only = not self._plans_code_changes(session)
        for agent_id in new_ids:
            note = "activated during reassessment"
            if read_only:  # round-2 finding: a docs request gained a test file
                session.read_only.add(agent_id)
                note += "; read-only: the request plans no code changes"
            self._set(session, AgentRun(agent_id), S.SELECTED, note)
        self._schedule(session, stage, new_ids)

    def _overlapping(self, session: _Session, agent_id: str, new_ids: list[str]) -> str | None:
        """An agent already in the run that writes the same artefact as ``agent_id``."""
        group = overlap_group(self.registry, agent_id)
        if group is None:
            return None
        return next((a for a in [*session.runs, *new_ids]
                     if overlap_group(self.registry, a) == group), None)

    def _schedule(self, session: _Session, current: Stage, new_ids: list[str]) -> None:
        urgent: list[str] = []
        for agent_id in new_ids:
            phase = self.registry.get(agent_id).phase
            idx = next((i for i, s in enumerate(session.pending) if s.phase == phase), None)
            if phase > current.phase and idx is not None:
                stage = session.pending[idx]
                session.pending[idx] = Stage(phase, stage.agent_ids + (agent_id,))
            elif phase > current.phase:
                session.pending.append(Stage(phase, (agent_id,)))
                session.pending.sort(key=lambda s: s.phase)  # stable: keeps split stages ordered
            else:
                urgent.append(agent_id)  # earlier/same phase: run next as follow-up
        if urgent:
            session.pending.insert(0, Stage(current.phase, tuple(urgent)))

    # ------------------------------------------------------------ helpers
    def _set(self, session: _Session, run: AgentRun, state: AgentState, note: str,
             **kwargs: object) -> AgentRun:
        new_run = transition(run, state, **kwargs)
        session.runs[run.agent_id] = new_run
        session.events.append(f"[{state.value}] {run.agent_id}: {note}")
        return new_run

    def _stop_remaining(self, session: _Session, stage: Stage, reason: str) -> None:
        for s in [stage, *session.pending]:
            for agent_id in s.agent_ids:
                run = session.runs[agent_id]
                if run.state not in TERMINAL_STATES:
                    if is_essential(self.registry.get(agent_id)):
                        self._escalate(session, agent_id, f"essential check not run: {reason}")
                    self._set(session, run, S.STOPPED, reason, error=reason)
        session.executed.extend([stage, *session.pending])  # keep them visible in the report
        session.pending.clear()

    def _report(self, session: _Session) -> OrchestrationReport:
        analysis = session.plan.analysis
        final_analysis = replace(analysis, selections=analysis.selections + tuple(session.added))
        plan = ActivationPlan(final_analysis, tuple(session.executed),
                              len(self.registry) - len(session.runs))
        return OrchestrationReport(
            request=session.request,
            plan=plan,
            runs=tuple(session.runs.values()),
            events=tuple(session.events),
            total_input_tokens=session.input_tokens,
            total_output_tokens=session.output_tokens,
            escalations=tuple(session.escalations),
            files_changed=tuple(dict.fromkeys(session.files_changed)),
            test_runs=tuple(session.test_runs),
            undelivered=session.undelivered,
        )
