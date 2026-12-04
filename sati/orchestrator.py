"""The single Master Orchestrator Agent.

It is the only component that changes an agent's lifecycle state. Agents
(executors) receive prepared tasks and return results; they never activate,
schedule or stop themselves or each other.

Resource handling per agent, all decided here:
route model -> build relevant context -> check cache -> check call and spend
limits -> request a token grant (essential checks may use the reserve, and a
human may approve an overrun) -> execute -> book actual spend -> validate.

Round-3 additions: failures are classified (a usage limit pauses the run, an
environment failure is escalated at once), every run is checkpointed and can be
resumed, the run has an optional deadline, the verifier checks acceptance
criteria, and a generalist takes over from a specialist that keeps failing.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import replace
from functools import partial
from typing import Callable

from sati import workspace
from sati.allocation import PlanEstimate, Prepared, ResourceAllocator
from sati.analyzer import (AnalysisError, HeuristicAnalyzer, TaskAnalyzer, overlap_group,
                           tokenize)
from sati.approval import AGENT_SENSITIVITY, ApprovalGate
from sati.cache import analysis_from_dict, analysis_to_dict, cache_key
from sati.executors import Executor
from sati.evidence import ProjectEvidence, claims_change, unbacked_change_claims
from sati.failures import SAME_TIER_CLASSES, FailureClass, classify_failure
from sati.findings import blocking_in_scope, findings_event, fix_note
from sati.intent import READ_ONLY_INTENTS, Intent
from sati.journal import new_run_id
from sati.lifecycle import TERMINAL_STATES, transition
from sati.models import (
    EDIT_PHASES,
    ActivationPlan,
    AgentRun,
    AgentSpec,
    AgentState,
    CriterionResult,
    ExecutionResult,
    OrchestrationReport,
    Phase,
    Selection,
    SensitiveAction,
    Stage,
)
from sati.planner import build_plan
from sati.policy import is_essential
from sati.registry import AgentRegistry
from sati.reporting import report_status, report_summary  # noqa: F401 (re-export)
from sati.resources import ResourceManager
from sati.routing import RoutingError
from sati.services import PlatformServices
from sati.session import (DEADLINE_STOP, RunSession, decode_session, encode_session,
                          held_for_approval, needs_rerun)
from sati.standards import QUALITY_GATE_CRITERIA, test_ownership, writes_tests
from sati.testing import TestRun, run_tests

logger = logging.getLogger(__name__)
S = AgentState

DEFAULT_MAX_ATTEMPTS = 2
DEFAULT_MAX_ADDED_AGENTS = 8
# wf2 live rerun 2: the single round misdiagnosed a failure and the run ended red. A
# second round runs only while tests (or acceptance criteria) are still failing.
DEFAULT_REMEDIATION_ROUNDS = 2
REMEDIATION_AGENT = "build-error-resolver"  # existing agent that fixes failing builds/tests
CRITERIA_VERIFIER = "code-review-agent"  # checks the acceptance criteria at the end
MAX_CRITERIA = 8
CRITERION_CHARS = 300
# A specialist that keeps failing hands over to its domain's generalist once.
GENERALIST_FALLBACK = {"frontend": "frontend-developer", "backend": "backend-developer",
                       "mobile": "mobile-app-developer"}
# "added tests", "wrote unit tests", "created a test file" in an agent's summary. Past
# tense only: a summary that repeats the request ("Add a unit test") claims nothing.
TEST_CLAIM = re.compile(r"\b(?:added|wrote|written|created)\b[^.]{0,40}?\btests?\b",
                        re.IGNORECASE)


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
        max_run_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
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
        self._max_run_seconds = max_run_seconds
        self._clock = clock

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
        if self.services.cache is None or self._analyzer.name in ("heuristic", "master"):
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

    def execute(self, request: str, plan: ActivationPlan,
                run_id: str | None = None) -> OrchestrationReport:
        session = RunSession(request=request, plan=plan, run_id=run_id or new_run_id(),
                             tokens=tokenize(request), pending=list(plan.stages))
        if plan.analysis.intent in READ_ONLY_INTENTS:
            # Round-3: a question or diagnosis must not change the project.
            session.read_only = set(plan.agent_ids)
        self.services.context.begin_run()  # agents see decisions recorded up to now
        for agent_id in plan.agent_ids:
            self._set(session, AgentRun(agent_id), S.SELECTED, "selected by Master Agent")
        return self._drive(session)

    def resume(self, run_id: str,
               approved: frozenset[SensitiveAction] = frozenset()) -> OrchestrationReport:
        """Continue a checkpointed run: unfinished agents run again, finished ones stay.

        Agents stopped only because a human was not there to approve are re-run when
        the action is now in ``approved``. Completed work and applied files are kept.
        """
        journal = self.services.journal
        if journal is None:
            raise ValueError("resuming needs a state directory (--state-dir)")
        session = decode_session(journal.load_checkpoint(run_id), self.registry)
        session.tokens = tokenize(session.request)
        session.paused = ""
        session.undelivered = False  # judged again when the resumed run finishes
        reset = [agent_id for agent_id, run in session.runs.items()
                 if needs_rerun(run, approved)]
        verifier = session.runs.get(CRITERIA_VERIFIER)
        if (verifier is not None and verifier.state == S.COMPLETED and any(
                self.registry.get(a).phase in EDIT_PHASES for a in reset)):
            # Work that was held back now runs, so the criteria are checked again.
            reset.append(CRITERIA_VERIFIER)
            session.unmet_criteria = []
        for agent_id in reset:
            # A fresh run gets fresh retry bookkeeping (review: a stale last error made
            # the first resumed failure count as a "repeated identical failure").
            session.last_errors.pop(agent_id, None)
            session.same_tier_retries.pop(agent_id, None)
            session.fallbacks_used.discard(agent_id)
            self._set(session, AgentRun(agent_id), S.SELECTED, "resumed by the Master")
        self._reschedule(session, reset)
        session.events.append(f"[RESUMED] {len(reset)} agent(s) to run"
                              + (f"; approved: {', '.join(sorted(a.value for a in approved))}"
                                 if approved else ""))
        self.services.context.begin_run()
        return self._drive(session)

    def _reschedule(self, session: RunSession, reset: list[str]) -> None:
        """Pending stages keep only agents that still have to run; others are added."""
        keep = set(reset)
        pending = [Stage(st.phase, tuple(a for a in st.agent_ids if a in keep))
                   for st in session.pending]
        scheduled = {a for st in pending for a in st.agent_ids}
        for agent_id in reset:
            if agent_id in scheduled:
                continue
            phase = self.registry.get(agent_id).phase
            idx = next((i for i, st in enumerate(pending) if st.phase == phase), None)
            if idx is None:
                pending.append(Stage(phase, (agent_id,)))
            else:
                pending[idx] = Stage(phase, pending[idx].agent_ids + (agent_id,))
        session.pending = sorted((st for st in pending if st.agent_ids), key=lambda s: s.phase)

    def _drive(self, session: RunSession) -> OrchestrationReport:
        started = self._clock()
        while session.pending and not session.paused:
            stage = session.pending.pop(0)
            if self.resources.exhausted:
                self._stop_remaining(session, stage, "token budget exhausted")
                break
            if (self._max_run_seconds is not None
                    and self._clock() - started > self._max_run_seconds):
                self._stop_remaining(session, stage, DEADLINE_STOP)
                break
            session.current = stage
            self._run_stage(session, stage)
            session.current = None
            session.executed.append(stage)
            if session.paused:
                break
            self._reassess(session, stage)
            self._maybe_run_tests(session)
            self._checkpoint(session)
        if not session.paused:
            self._check_delivery(session)
        self.services.monitor.peak_concurrency = self.services.controller.peak_concurrency
        report = self._report(session)
        self._checkpoint(session)
        self._record(report)
        if not report.paused and not report.pending_approvals:  # count each run once
            self.services.lessons.record_outcome(sorted(session.lessons_shown),
                                                 report.succeeded)
        return report

    def _plans_code_changes(self, session: RunSession) -> bool:
        if session.plan.analysis.intent in READ_ONLY_INTENTS:
            return False
        return any(s.phase == Phase.BUILD for s in session.plan.stages)

    def _edits_possible(self) -> bool:
        return (bool(getattr(self._executor, "edits_enabled", False))
                and self.services.project_root is not None)

    def _check_delivery(self, session: RunSession) -> None:
        """Round-2 findings: say so when a build applied nothing or tests went unrun."""
        held = held_for_approval(session)
        if (getattr(self._executor, "edits_enabled", False) and not session.files_changed
                and self._plans_code_changes(session) and not held):  # held: not yet due
            session.undelivered = True
            self._escalate(session, "master-orchestrator",
                           "build request finished but no change was applied to the project")
        if not self.services.test_command:
            tests = sorted({p for p in session.files_changed if workspace.is_test_file(p)})
            if tests:
                self._escalate(session, "master-orchestrator",
                               "test files changed but no test command is configured, so "
                               "they were not run: " + ", ".join(tests))

    def _run_stage(self, session: RunSession, stage: Stage) -> None:
        queued = [a for a in stage.agent_ids if self._admit(session, a)]
        while queued:
            results = self._dispatch(session, queued)
            for agent_id, (outcome, seconds) in results.items():
                self._settle(session, agent_id, outcome, seconds)
            queued = [a for a in results if self._should_retry(session, a)]
            if session.paused:
                queued = []  # no more calls into an exhausted plan; resume re-runs them
            if queued:  # one backoff per retry round, not one per failed agent
                attempts = max(session.runs[a].attempts for a in queued)
                delay = self.services.controller.backoff(attempts)
                for agent_id in queued:
                    self._set(session, session.runs[agent_id], S.QUEUED,
                              f"retrying failed task after {delay:.1f}s backoff")

    def _should_retry(self, session: RunSession, agent_id: str) -> bool:
        run = session.runs[agent_id]
        if run.state != S.FAILED:
            return False
        failure = classify_failure(run.error)
        if failure == FailureClass.LIMIT:
            # Retrying cannot help until the plan's limit resets: pause, keep state.
            if not session.paused:
                session.paused = f"Claude usage limit reached ({agent_id}): {run.error}"
                session.events.append(f"[PAUSED] {session.paused}; continue later with "
                                      f"'sati resume {session.run_id}'")
            return False
        if failure == FailureClass.ENVIRONMENT:
            self._escalate(session, agent_id, f"cannot run on this machine: {run.error}")
            self._set(session, run, S.STOPPED, "environment failure; a retry cannot help",
                      error=run.error)
            return False
        if self.resources.exhausted:
            self._stop_failed(session, run, "token budget exhausted; no retry")
        elif failure not in SAME_TIER_CLASSES and session.last_errors.get(agent_id) == run.error:
            self._escalate(session, agent_id, f"repeated identical failure: {run.error}")
            self._set(session, run, S.STOPPED, "repeated failure; escalated to Master Agent",
                      error=run.error)
            self._fall_back(session, agent_id)
        elif run.attempts < self._max_attempts:
            session.last_errors[agent_id] = run.error or ""
            self.services.monitor.record_retry(agent_id)
            if failure == FailureClass.TRANSIENT:  # not the model's fault: same tier
                session.same_tier_retries[agent_id] = (
                    session.same_tier_retries.get(agent_id, 0) + 1)
            return True
        else:
            self._stop_failed(session, run, "out of retries")
            self._fall_back(session, agent_id)
        return False

    def _stop_failed(self, session: RunSession, run: AgentRun, reason: str) -> None:
        if is_essential(self.registry.get(run.agent_id)):
            self._escalate(session, run.agent_id,
                           f"essential check not completed ({reason}): {run.error}")
        self._set(session, run, S.STOPPED, reason, error=run.error)  # keep the evidence

    def _fall_back(self, session: RunSession, agent_id: str) -> None:
        """Give a failed specialist's task to its domain generalist, once."""
        generalist = GENERALIST_FALLBACK.get(self.registry.get(agent_id).domain)
        if (generalist is None or generalist == agent_id or generalist in session.runs
                or agent_id in session.fallbacks_used or len(session.added) >= self._max_added):
            return
        session.fallbacks_used.add(agent_id)
        session.added.append(Selection(generalist, f"takes over from {agent_id} after "
                                                   "repeated failure"))
        if agent_id in session.read_only or held_for_approval(session):
            session.read_only.add(generalist)  # never edits around a pending approval
        self._set(session, AgentRun(generalist), S.SELECTED,
                  f"fallback for {agent_id} after repeated failure")
        session.pending.insert(0, Stage(self.registry.get(generalist).phase, (generalist,)))

    def _admit(self, session: RunSession, agent_id: str) -> bool:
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

    def _dispatch(self, session: RunSession, agent_ids: list[str]
                  ) -> dict[str, tuple[object, float]]:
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

    def _criteria_for(self, session: RunSession, agent_id: str) -> tuple[str, ...]:
        """Acceptance criteria for the verifier: the analyst's, or the request itself.

        Once code has been written the quality gate is checked too, so poor code
        goes through the same fix-and-re-check round as an unmet requirement.
        """
        if agent_id != CRITERIA_VERIFIER or session.plan.analysis.intent != Intent.CHANGE:
            return ()
        criteria = tuple(session.criteria) or (
            f"The change fulfils the request: {session.request}"[:CRITERION_CHARS],)
        if any(spec.phase == Phase.BUILD for spec, _ in session.completed):
            criteria += QUALITY_GATE_CRITERIA
        return criteria

    @staticmethod
    def _changed_files_for(session: RunSession, spec: AgentSpec) -> tuple[str, ...]:
        """Check agents judge the applied files, not only the builders' own handover."""
        if spec.phase < Phase.VERIFY:
            return ()
        return tuple(dict.fromkeys(session.files_changed))

    def _lessons_for(self, session: RunSession, spec: AgentSpec) -> tuple[str, ...]:
        """Approved lessons for the agent's phase, shown before it starts."""
        lessons = self.services.lessons.for_phase(spec.phase)
        session.lessons_shown.update(lesson.name for lesson in lessons)
        return tuple(lesson.advice for lesson in lessons)

    def _test_ownership_for(self, session: RunSession, spec: AgentSpec) -> str:
        """One owner for the tests, so build and test agents do not both write them."""
        if spec.agent_id in session.read_only or spec.agent_id == REMEDIATION_AGENT:
            return ""  # the resolver follows the Master's note on what to fix
        writers = [self.registry.get(a).name for a in session.runs
                   if writes_tests(self.registry.get(a))]
        return test_ownership(spec, writers)

    def _allocate(self, session: RunSession, agent_id: str, calls_in_batch: int = 0
                  ) -> Prepared | None:
        """Route, build context, check cache and limits, then reserve tokens."""
        run = session.runs[agent_id]
        spec = self.registry.get(agent_id)
        essential = is_essential(spec)
        try:
            prepared = self._allocator.prepare(spec, session.request, session.plan.analysis,
                                               session.tokens, session.completed,
                                               # conflicts and timeouts are not model
                                               # failures, so their retry keeps the tier
                                               attempt=run.attempts + 1
                                               - session.same_tier_retries.get(agent_id, 0),
                                               notes=tuple(session.notes),
                                               read_only=agent_id in session.read_only,
                                               criteria=self._criteria_for(session, agent_id),
                                               changed_files=self._changed_files_for(session,
                                                                                     spec),
                                               test_ownership=self._test_ownership_for(
                                                   session, spec),
                                               lessons=self._lessons_for(session, spec))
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

    def _refuse(self, session: RunSession, agent_id: str, reason: str, essential: bool) -> None:
        if essential:
            self._escalate(session, agent_id, f"essential check not run: {reason}")
        self.services.monitor.audit("refused", agent_id, reason)
        self._set(session, session.runs[agent_id], S.STOPPED, reason, error=reason)
        return None

    def _escalate(self, session: RunSession, agent_id: str, message: str,
                  lesson: tuple[str, Phase] | None = None) -> None:
        """Raise ``message`` to the human; ``lesson`` (kind, phase) also records it as a
        candidate lesson for that phase's agents."""
        entry = f"{agent_id}: {message}"
        if entry in session.escalations:
            return  # e.g. the delivery check repeated after a resume
        session.escalations.append(entry)
        if lesson is not None:
            self.services.lessons.observe(*lesson, entry)
        session.events.append(f"[ESCALATION] {entry}")
        self.services.monitor.audit("escalation", agent_id, message)

    def _settle(self, session: RunSession, agent_id: str, outcome: object,
                seconds: float) -> None:
        run = session.runs[agent_id]
        prepared = session.prepared[agent_id]
        tokens_in, tokens_out = self._allocator.settle(prepared, outcome, seconds)
        session.input_tokens += tokens_in
        session.output_tokens += tokens_out
        if isinstance(outcome, Exception):
            self._set(session, run, S.FAILED, f"error: {outcome}", error=str(outcome))
            self._checkpoint(session)
            return
        assert isinstance(outcome, ExecutionResult)
        run = self._set(session, run, S.REVIEW, "validating output", result=outcome)
        problem = self._validate(outcome)
        if problem:
            self._set(session, run, S.FAILED, problem, error=problem)
            self._checkpoint(session)
            return
        allowed, why = self._approval.check(agent_id, outcome.sensitive_actions, outcome.summary)
        if not allowed:
            self._set(session, run, S.STOPPED, why, error=why)
            self._checkpoint(session)
            return
        if outcome.changes and not self._apply_changes(session, agent_id, outcome):
            self._checkpoint(session)
            return
        self._set(session, run, S.COMPLETED, why or "output accepted")
        spec = self.registry.get(agent_id)
        session.completed.append((spec, outcome))
        self._allocator.store(prepared, outcome)
        self.services.context.remember(spec, outcome)
        self._check_claims(session, agent_id, outcome)
        if spec.phase == Phase.DISCOVERY:
            self._collect_criteria(session, outcome)
        if agent_id == CRITERIA_VERIFIER and prepared.task.criteria:
            self._verify_criteria(session, outcome, prepared.task.criteria)
        self._act_on_findings(session, agent_id, outcome)
        self._checkpoint(session)

    # ------------------------------------------------ verification (round 3)
    def _check_claims(self, session: RunSession, agent_id: str,
                      outcome: ExecutionResult) -> None:
        """An agent that could edit must not claim changes or tests it did not make."""
        spec = self.registry.get(agent_id)
        could_edit = (self._edits_possible() and spec.phase in EDIT_PHASES
                      and agent_id not in session.read_only)
        if not could_edit:
            return
        changed = [c.path for c in outcome.changes]
        if not changed and claims_change(outcome.summary):
            self._escalate(session, agent_id, "summary claims changes but changed no files; "
                                              "check its claims", ("false-claim", spec.phase))
        unbacked = unbacked_change_claims(outcome.summary, changed)
        if changed and unbacked:
            self._escalate(session, agent_id, "summary says it changed "
                           + ", ".join(unbacked) + ", but it did not change them; "
                                                   "check its claims", ("false-claim", spec.phase))
        if TEST_CLAIM.search(outcome.summary) and not any(
                workspace.is_test_file(p) for p in changed):
            self._escalate(session, agent_id, "summary says tests were added, but no test "
                                              "file was changed; check its claims")

    def _collect_criteria(self, session: RunSession, outcome: ExecutionResult) -> None:
        for criterion in outcome.acceptance_criteria:
            text = " ".join(criterion.split())[:CRITERION_CHARS]
            if text and text not in session.criteria and len(session.criteria) < MAX_CRITERIA:
                session.criteria.append(text)

    def _verify_criteria(self, session: RunSession, outcome: ExecutionResult,
                         asked: tuple[str, ...]) -> None:
        results = outcome.criteria_results
        if not results:
            if session.criteria:  # agent-written criteria deserve an explicit verdict
                self._escalate(session, CRITERIA_VERIFIER,
                               "did not report on the acceptance criteria")
            return
        if len(results) < len(asked):  # a skipped criterion must not pass silently
            self._escalate(session, CRITERIA_VERIFIER,
                           f"did not report on {len(asked) - len(results)} of "
                           f"{len(asked)} acceptance criteria")
        unmet = [r.criterion for r in results if not r.met]
        unverified = self._unverified_criteria(session, results)
        # Unverified ones keep the run from passing, but the review is wrong, not the
        # code, so only genuinely unmet criteria get a fix round.
        session.unmet_criteria = unmet + unverified
        verdict = "all met" if not unmet else f"{len(unmet)} unmet"
        if unverified:
            verdict += f", {len(unverified)} unverified"
        session.events.append(f"[CRITERIA] {len(results)} checked: {verdict}")
        if unmet and not self._held_for_approval(session, "acceptance criteria not met"):
            self._remediate_criteria(session, unmet)

    def _unverified_criteria(self, session: RunSession,
                             results: tuple[CriterionResult, ...]) -> list[str]:
        """Met criteria whose evidence cites files or tests that do not exist."""
        root = self.services.project_root
        if root is None:
            return []  # nothing to check the evidence against
        project = ProjectEvidence(root)
        unverified = []
        for result in (r for r in results if r.met):
            if not project.cites_anything(result.evidence):
                self._escalate(session, CRITERIA_VERIFIER,
                               f"no file or test cited as evidence for: {result.criterion}")
                continue
            missing = project.missing(result.evidence)
            if missing:
                unverified.append(f"{result.criterion} (unverified: evidence cites missing "
                                  + ", ".join(missing) + ")")
        if unverified:
            self._escalate(session, CRITERIA_VERIFIER, "evidence cites files or tests that "
                           "do not exist: " + "; ".join(unverified),
                           ("unverified-evidence", Phase.VERIFY))
        return unverified

    def _held_for_approval(self, session: RunSession, problem: str) -> bool:
        """True (and escalated) when agents wait for approval: no fix round then.

        Live approval run: with dead-code-cleaner held for file_deletion, the
        criteria fix round sent build-error-resolver, which did the held work
        without approval. The held agents run on resume, and the checks repeat.
        """
        held = held_for_approval(session)
        if held:
            self._escalate(session, "master-orchestrator",
                           f"{problem} while {', '.join(held)} wait for approval; "
                           "no automatic fix round until they have run")
        return bool(held)

    def _remediate_criteria(self, session: RunSession, unmet: list[str]) -> None:
        listed = "; ".join(unmet)
        if not self._edits_possible() or session.remediation_rounds >= self._max_remediation:
            self._escalate(session, "master-orchestrator",
                           f"acceptance criteria not met: {listed}", ("unmet-criteria", Phase.BUILD))
            return
        if not self._start_resolver(session, "unmet acceptance criteria", (
                "Master Orchestrator acceptance check",
                "Acceptance criteria not met:\n" + "\n".join(f"- {c}" for c in unmet)
                + "\nChange the code so each criterion holds; keep the existing tests "
                  "passing.")):
            return
        self._set(session, AgentRun(CRITERIA_VERIFIER), S.SELECTED,
                  "re-checks the acceptance criteria after the fix")
        session.pending.insert(1, Stage(self.registry.get(CRITERIA_VERIFIER).phase,
                                        (CRITERIA_VERIFIER,)))

    def _act_on_findings(self, session: RunSession, agent_id: str,
                         outcome: ExecutionResult) -> None:
        """Fix critical/high findings in changed files, then let the reporter re-check."""
        if outcome.findings:
            session.events.append(findings_event(agent_id, outcome.findings))
        blocking = blocking_in_scope(outcome.findings, session.files_changed)
        if not blocking:
            session.open_findings.pop(agent_id, None)  # a clean re-check resolves them
            return
        session.open_findings[agent_id] = [f.describe() for f in blocking]
        if self._held_for_approval(session, "blocking findings"):
            return
        if not self._edits_possible() or session.remediation_rounds >= self._max_remediation:
            self._escalate(session, agent_id, "findings not resolved: "
                           + "; ".join(session.open_findings[agent_id]),
                           ("unresolved-findings", Phase.BUILD))
            return
        note = fix_note(self.registry.get(agent_id).name, blocking)
        resolver = session.runs.get(REMEDIATION_AGENT)
        if resolver is not None and resolver.state == S.SELECTED:
            session.notes.append(note)  # a fix round is already scheduled: add to it
        elif not self._start_resolver(session, "blocking findings", note):
            return
        self._schedule_recheck(session, agent_id, "re-checks its findings after the fix")

    def _schedule_recheck(self, session: RunSession, agent_id: str, why: str) -> None:
        """Run ``agent_id`` again right after the scheduled remediation round."""
        if any(agent_id in stage.agent_ids for stage in session.pending):
            return
        after = next((i + 1 for i, stage in enumerate(session.pending)
                      if REMEDIATION_AGENT in stage.agent_ids), 0)
        self._set(session, AgentRun(agent_id), S.SELECTED, why)
        session.pending.insert(after, Stage(self.registry.get(agent_id).phase, (agent_id,)))

    # ------------------------------------------------- applying agent edits
    def _apply_changes(self, session: RunSession, agent_id: str,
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
            session.same_tier_retries[agent_id] = session.same_tier_retries.get(agent_id, 0) + 1
            self._set(session, run, S.FAILED, reason, error=reason)
            return False
        session.files_changed.extend(applied)
        session.applied_by[agent_id] = session.applied_by.get(agent_id, 0) + len(applied)
        session.events.append(f"[APPLIED] {agent_id}: {len(applied)} file(s): "
                              + ", ".join(applied))
        self.services.monitor.audit("changes_applied", agent_id, ", ".join(applied))
        return True

    # ----------------------------------------------------- Master test runs
    def _maybe_run_tests(self, session: RunSession) -> None:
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
        if result.passed:
            svc.context.remember_fact("test command", result.command)  # verified: it ran
        else:
            self._remediate(session, result)

    def _remediate(self, session: RunSession, result: TestRun) -> None:
        if session.remediation_rounds >= self._max_remediation:
            self._escalate(session, "master-orchestrator",
                           f"tests still failing after {session.remediation_rounds} "
                           f"remediation round(s): {result.command}")
            proposed = self.services.lessons.propose(result.output_tail)
            if proposed:
                session.events.append("[LESSONS] candidates for review: " + ", ".join(proposed))
            return
        if not result.launched:
            # A missing or broken test command is not a code bug an agent can fix.
            self._escalate(session, "master-orchestrator",
                           f"test command could not run: {result.output_tail}")
            return
        if self._held_for_approval(session, "tests failing"):
            return
        detail = f"FAILED: {result.command}\n{result.output_tail}"
        # Curated lessons, e.g. a stale xfail marker or a file left open on Windows.
        for lesson in self.services.lessons.matching(result.output_tail):
            detail += "\n" + lesson.advice
            session.lessons_shown.add(lesson.name)
        if not self._start_resolver(session, "failing tests",
                                    ("Master Orchestrator test run", detail)):
            return
        verifier = session.runs.get(CRITERIA_VERIFIER)
        if (verifier is not None and verifier.state == S.COMPLETED
                and self._criteria_for(session, CRITERIA_VERIFIER)):
            # The fix changes code the criteria and the quality gate were checked
            # against: check them again, even when no analyst wrote criteria.
            self._set(session, AgentRun(CRITERIA_VERIFIER), S.SELECTED,
                      "re-checks the acceptance criteria after the test fix")
            session.pending.insert(1, Stage(self.registry.get(CRITERIA_VERIFIER).phase,
                                            (CRITERIA_VERIFIER,)))

    def _start_resolver(self, session: RunSession, why: str, note: tuple[str, str]) -> bool:
        """Schedule one remediation round with ``note`` as guidance. False if not possible."""
        previous = session.runs.get(REMEDIATION_AGENT)
        if previous is not None and previous.state not in TERMINAL_STATES:
            self._escalate(session, "master-orchestrator",
                           f"{why} while {REMEDIATION_AGENT} is still scheduled")
            return False
        session.remediation_rounds += 1
        session.awaiting_retest = True
        session.notes.append(note)
        # A planned or earlier run of the resolver gets a fresh run for this round.
        self._set(session, AgentRun(REMEDIATION_AGENT), S.SELECTED,
                  f"activated by the Master to fix {why}")
        if previous is None:
            session.added.append(Selection(REMEDIATION_AGENT, why))
        session.pending.insert(0, Stage(self.registry.get(REMEDIATION_AGENT).phase,
                                        (REMEDIATION_AGENT,)))
        return True

    @staticmethod
    def _validate(result: ExecutionResult) -> str | None:
        if result.blocked:
            return f"agent reported blocked: {result.summary}"
        if not result.summary.strip() or not result.deliverable.strip():
            return "empty summary or deliverable"
        return None

    # -------------------------------------------------------- reassessment
    def _reassess(self, session: RunSession, stage: Stage) -> None:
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
                    session.unmatched_expertise.append(need)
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
        held = held_for_approval(session)
        for agent_id in new_ids:
            note = "activated during reassessment"
            if read_only:  # round-2 finding: a docs request gained a test file
                session.read_only.add(agent_id)
                note += "; read-only: the request plans no code changes"
            elif held:  # live approval run 3: an added agent did the held agent's work
                session.read_only.add(agent_id)
                note += f"; read-only: {', '.join(held)} wait for approval"
            self._set(session, AgentRun(agent_id), S.SELECTED, note)
        self._schedule(session, stage, new_ids)

    def _overlapping(self, session: RunSession, agent_id: str,
                     new_ids: list[str]) -> str | None:
        """An agent already in the run that writes the same artefact as ``agent_id``."""
        group = overlap_group(self.registry, agent_id)
        if group is None:
            return None
        return next((a for a in [*session.runs, *new_ids]
                     if overlap_group(self.registry, a) == group), None)

    def _schedule(self, session: RunSession, current: Stage, new_ids: list[str]) -> None:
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
    def _set(self, session: RunSession, run: AgentRun, state: AgentState, note: str,
             **kwargs: object) -> AgentRun:
        new_run = transition(run, state, **kwargs)
        session.runs[run.agent_id] = new_run
        event = f"[{state.value}] {run.agent_id}: {note}"
        session.events.append(event)
        if self.services.journal is not None:
            self.services.journal.event(session.run_id, event)
        return new_run

    def _checkpoint(self, session: RunSession) -> None:
        if self.services.journal is not None:
            self.services.journal.checkpoint(session.run_id, encode_session(session))

    def _stop_remaining(self, session: RunSession, stage: Stage, reason: str) -> None:
        for s in [stage, *session.pending]:
            for agent_id in s.agent_ids:
                run = session.runs[agent_id]
                if run.state not in TERMINAL_STATES:
                    if is_essential(self.registry.get(agent_id)):
                        self._escalate(session, agent_id, f"essential check not run: {reason}")
                    self._set(session, run, S.STOPPED, reason, error=reason)
        session.executed.extend([stage, *session.pending])  # keep them visible in the report
        session.pending.clear()

    def _report(self, session: RunSession) -> OrchestrationReport:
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
            run_id=session.run_id,
            criteria=tuple(session.criteria),
            unmet_criteria=tuple(session.unmet_criteria),
            open_findings=tuple(f for found in session.open_findings.values() for f in found),
            added=tuple(sel.agent_id for sel in session.added),
            applied_by=tuple(session.applied_by.items()),
            unmatched_expertise=tuple(dict.fromkeys(session.unmatched_expertise)),
            pending_approvals=self._approval.pending,
            paused=session.paused,
        )

    def _record(self, report: OrchestrationReport) -> None:
        """Write the run's outcome for ``sati history`` (needs a state directory)."""
        if self.services.journal is not None:
            self.services.journal.report(report.run_id, report_summary(report))
