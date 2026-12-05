"""Verification and remediation for the Master Orchestrator.

Split out of ``sati.orchestrator`` (agent review follow-up): checks on what agents
claim and cite, acceptance criteria, structured findings, the Master's own test
runs, and the fix-and-re-check rounds they trigger. ``MasterOrchestrator``
inherits these methods unchanged. They rely on the orchestrator's ``registry``,
``services`` and ``_max_remediation``, and on its helpers ``_escalate``, ``_set``,
``_edits_possible`` and ``_criteria_for``. Which agent verifies the criteria and which
repairs failures depends on the plan (``_verifier``, ``_resolver``: sati.academic_run).
"""

from __future__ import annotations

from sati import workspace
from sati.academic_run import REMEDIATION_AGENT  # noqa: F401 (re-export)
from sati.evidence import ProjectEvidence, claims_change, claims_tests, unbacked_change_claims
from sati.findings import blocking_in_scope, findings_event, fix_note
from sati.lifecycle import TERMINAL_STATES
from sati.models import (AgentRun, AgentState, CriterionResult, EDIT_PHASES, ExecutionResult,
                         Phase, Selection, Stage)
from sati.session import RunSession, held_for_approval
from sati.testing import TestRun, run_tests

S = AgentState

MAX_CRITERIA = 8
CRITERION_CHARS = 300


class VerificationMixin:
    """Methods of MasterOrchestrator that check agents' work and repair it."""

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
        if claims_tests(outcome.summary) and not any(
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
        verifier = self._verifier(session)
        results = outcome.criteria_results
        if not results:
            if session.criteria:  # agent-written criteria deserve an explicit verdict
                self._escalate(session, verifier,
                               "did not report on the acceptance criteria")
            return
        if len(results) < len(asked):  # a skipped criterion must not pass silently
            self._escalate(session, verifier,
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
        verifier = self._verifier(session)
        unverified = []
        for result in (r for r in results if r.met):
            if not project.cites_anything(result.evidence):
                self._escalate(session, verifier,
                               f"no file or test cited as evidence for: {result.criterion}")
                continue
            missing = project.missing(result.evidence)
            if missing:
                unverified.append(f"{result.criterion} (unverified: evidence cites missing "
                                  + ", ".join(missing) + ")")
        if unverified:
            self._escalate(session, verifier, "evidence cites files or tests that "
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
                + "\nChange the work so each criterion holds; keep the existing tests "
                  "passing.")):
            return
        verifier = self._verifier(session)
        self._set(session, AgentRun(verifier), S.SELECTED,
                  "re-checks the acceptance criteria after the fix")
        session.pending.insert(1, Stage(self.registry.get(verifier).phase, (verifier,)))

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
        resolver = session.runs.get(self._resolver(session))
        if resolver is not None and resolver.state == S.SELECTED:
            session.notes.append(note)  # a fix round is already scheduled: add to it
        elif not self._start_resolver(session, "blocking findings", note):
            return
        self._schedule_recheck(session, agent_id, "re-checks its findings after the fix")

    def _schedule_recheck(self, session: RunSession, agent_id: str, why: str) -> None:
        """Run ``agent_id`` again right after the scheduled remediation round."""
        if any(agent_id in stage.agent_ids for stage in session.pending):
            return
        resolver = self._resolver(session)
        after = next((i + 1 for i, stage in enumerate(session.pending)
                      if resolver in stage.agent_ids), 0)
        self._set(session, AgentRun(agent_id), S.SELECTED, why)
        session.pending.insert(after, Stage(self.registry.get(agent_id).phase, (agent_id,)))

    # ----------------------------------------------------- Master test runs
    def _maybe_run_tests(self, session: RunSession) -> None:
        """After the last build/verify stage, run the project's tests and act on them."""
        svc = self.services
        if not svc.test_command or svc.project_root is None or not session.files_changed:
            return
        if self._academic(session):
            return  # a manuscript has no test suite; the provenance check covers it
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
        verifier_id = self._verifier(session)
        verifier = session.runs.get(verifier_id)
        if (verifier is not None and verifier.state == S.COMPLETED
                and self._criteria_for(session, verifier_id)):
            # The fix changes code the criteria and the quality gate were checked
            # against: check them again, even when no analyst wrote criteria.
            self._set(session, AgentRun(verifier_id), S.SELECTED,
                      "re-checks the acceptance criteria after the test fix")
            session.pending.insert(1, Stage(self.registry.get(verifier_id).phase,
                                            (verifier_id,)))

    def _start_resolver(self, session: RunSession, why: str, note: tuple[str, str]) -> bool:
        """Schedule one remediation round with ``note`` as guidance. False if not possible."""
        resolver = self._resolver(session)
        previous = session.runs.get(resolver)
        if previous is not None and previous.state not in TERMINAL_STATES:
            self._escalate(session, "master-orchestrator",
                           f"{why} while {resolver} is still scheduled")
            return False
        session.remediation_rounds += 1
        session.awaiting_retest = True
        session.notes.append(note)
        # A planned or earlier run of the resolver gets a fresh run for this round.
        self._set(session, AgentRun(resolver), S.SELECTED,
                  f"activated by the Master to fix {why}")
        if previous is None:
            session.added.append(Selection(resolver, why))
        session.pending.insert(0, Stage(self.registry.get(resolver).phase, (resolver,)))
        return True
