"""Academic runs for the Master Orchestrator: who verifies, who fixes, what is protected.

Split out like ``sati.verification`` (the orchestrator is near its size ceiling).
``MasterOrchestrator`` inherits these methods. In an academic plan:

- the manuscript reviewer checks the criteria, against the academic gate;
- the manuscript editor, not the build-error resolver, does fix rounds;
- only the editor may edit; every other agent reads;
- after the editor's changes are applied, the provenance check compares the
  manuscript with the original sources, and its blocking findings get a fix round.

In every plan, changes to a ``--source`` file are refused: the original stays intact.
"""

from __future__ import annotations

import os
import posixpath
from dataclasses import replace
from pathlib import Path

from sati.academic import ACADEMIC_GATE_CRITERIA, EDITOR, is_academic_plan, writers
from sati.findings import findings_event, normalise_path
from sati.intent import Intent
from sati.models import ActivationPlan, ExecutionResult, Finding, SensitiveAction
from sati.policy import criteria_verifier
from sati.provenance import check_manuscript, is_manuscript_file, missing_changelog
from sati.session import RunSession, held_for_approval
from sati.standards import QUALITY_GATE_CRITERIA

REMEDIATION_AGENT = "build-error-resolver"  # the code plans' resolver (sati.verification)
PROVENANCE = "provenance-check"  # reporter name for the Master's own integrity findings
MAX_SOURCE_BYTES = 2_000_000
# Review: "x/../thesis/ch3.md" or "Thesis/ch3.md" (Windows) must still count as a source.
_FOLD_CASE = os.name == "nt"


def _comparable(path: str) -> str:
    """A path in one canonical form: forward slashes, no "." or "..", case-folded on Windows."""
    normal = posixpath.normpath(normalise_path(path)).lstrip("/")
    return normal.casefold() if _FOLD_CASE else normal


class AcademicMixin:
    """Methods of MasterOrchestrator that adapt a run to academic work."""

    def _academic(self, session: RunSession) -> bool:
        return is_academic_plan(self.registry, session.plan.agent_ids)

    def _verifier(self, session: RunSession) -> str:
        return criteria_verifier(session.plan.agent_ids)

    def _resolver(self, session: RunSession) -> str:
        """Who repairs failed checks: the editor in an academic change, else the resolver."""
        if self._academic(session) and session.plan.analysis.intent == Intent.CHANGE:
            return EDITOR
        return REMEDIATION_AGENT

    def _gate_criteria(self, session: RunSession) -> tuple[str, ...]:
        return ACADEMIC_GATE_CRITERIA if self._academic(session) else QUALITY_GATE_CRITERIA

    def _academic_read_only(self, plan: ActivationPlan) -> set[str]:
        """Agents of an academic plan that may not edit: all but the editor."""
        if not is_academic_plan(self.registry, plan.agent_ids):
            return set()
        return set(plan.agent_ids) - writers(plan.agent_ids)

    # ---------------------------------------------------- protected sources
    def _record_sources(self, session: RunSession) -> None:
        """Protect the union of the run's recorded sources and this call's ``--source``.

        Review: a resume without ``--source`` silently dropped the protection.
        """
        merged = tuple(dict.fromkeys([*session.sources, *self.services.sources]))
        self.services.sources = merged
        session.sources = list(merged)

    def _is_source(self, path: str) -> bool:
        path = _comparable(path)
        return any(path == src or path.startswith(src + "/")
                   for src in map(_comparable, self.services.sources))

    def _guard_sources(self, session: RunSession, agent_id: str,
                       outcome: ExecutionResult) -> ExecutionResult:
        """Drop any change to an original source file and say so."""
        refused = [c.path for c in outcome.changes if self._is_source(c.path)]
        if not refused:
            return outcome
        self._escalate(session, agent_id, "refused changes to original source files: "
                       + ", ".join(refused) + "; write the manuscript to new files")
        return replace(outcome, changes=tuple(c for c in outcome.changes
                                              if not self._is_source(c.path)))

    # ---------------------------------------------------- provenance check
    def _read_text(self, path: Path) -> str | None:
        try:
            if path.stat().st_size > MAX_SOURCE_BYTES:
                return None
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def _texts(self, root: Path, rel_paths: list[str]) -> dict[str, str]:
        texts = {}
        for rel in rel_paths:
            text = self._read_text(root / rel)
            if text is not None:
                texts[rel] = text
        return texts

    def _source_files(self, root: Path) -> list[str]:
        files = []
        for src in self.services.sources:
            path = root / src
            candidates = sorted(path.rglob("*")) if path.is_dir() else [path]
            files += [p.relative_to(root).as_posix() for p in candidates
                      if p.is_file() and is_manuscript_file(p.name)]
        return files

    def _provenance_findings(self, session: RunSession, outcome: ExecutionResult
                             ) -> list[Finding]:
        root = self.services.project_root
        findings = []
        changed = [c.path for c in outcome.changes if c.action != "deleted"]
        # A log written earlier in the run counts (review: fix rounds that only touched
        # the manuscript were flagged again and burned the remediation budget).
        if missing_changelog(changed + session.files_changed):
            findings.append(Finding("high", changed[0], 0, "manuscript changed without a "
                                    "change log", "record each change in "
                                    "manuscript/CHANGELOG.md"))
        if not self.services.sources:
            self._escalate(session, "master-orchestrator", "no --source given: the "
                           "manuscript was not checked against the original dissertation")
            return findings
        sources = self._texts(root, self._source_files(root))
        if not sources:
            # A PDF, DOCX or oversized source would make every number look invented.
            self._escalate(session, "master-orchestrator", "no readable source text (use "
                           "Markdown or LaTeX under 2 MB): the manuscript was not checked "
                           "against the original dissertation")
            return findings
        manuscript = self._texts(root, [p for p in dict.fromkeys(session.files_changed)
                                        if is_manuscript_file(p)])
        checked = check_manuscript(sources, manuscript)
        if SensitiveAction.RESEARCH_CONTENT_CHANGE in outcome.sensitive_actions:
            # The human approved a change to findings: changed numbers are reported, not
            # blocking. Citations stay blocking: approval of a result is not of a source.
            checked = tuple(replace(f, severity="medium")
                            if f.blocking and f.issue.startswith("number ") else f
                            for f in checked)
        return findings + list(checked)

    def _check_provenance(self, session: RunSession, agent_id: str,
                          outcome: ExecutionResult) -> None:
        """After the editor's changes are applied, check them against the sources."""
        if (agent_id != EDITOR or not self._academic(session)
                or self.services.project_root is None):
            return
        if not outcome.changes:
            if PROVENANCE in session.open_findings:  # a fix round that changed nothing
                self._escalate(session, PROVENANCE, "fix round made no change; integrity "
                               "findings still open: "
                               + "; ".join(session.open_findings[PROVENANCE]))
            return
        findings = self._provenance_findings(session, outcome)
        if findings:
            session.events.append(findings_event(PROVENANCE, findings))
        blocking = [f for f in findings if f.blocking]
        if not blocking:
            session.open_findings.pop(PROVENANCE, None)
            return
        session.open_findings[PROVENANCE] = [f.describe() for f in blocking]
        if (held_for_approval(session) or not self._edits_possible()
                or session.remediation_rounds >= self._max_remediation):
            self._escalate(session, PROVENANCE, "integrity findings not resolved: "
                           + "; ".join(session.open_findings[PROVENANCE]))
            return
        self._start_resolver(session, "provenance findings", (
            "Master Orchestrator provenance check",
            "The manuscript differs from the original dissertation:\n"
            + "\n".join(f"- {f.describe()}" for f in blocking)
            + "\nRestore the source's values and citations, or report the change as a "
              "research_content_change for the author to approve."))
