"""Academic plans: dissertation-to-journal work, routed and checked as writing, not code.

Audit (audit/round-3/ACADEMIC_PUBLICATION_AUDIT.md): every academic change request
gained a feature implementer, a unit-testing agent and the code reviewer, because the
selection policy assumes the output is code. An academic plan instead:

* keeps the academic agents and, read-only, field specialists who can judge the
  content (statistics, ML, security ...); other matches ("review" picking the code
  reviewer, "risks" picking the risk manager) are dropped;
* has one writer, the manuscript editor, and every written change is peer reviewed,
  except pure proofreading;
* is checked against fidelity, attribution and journal compliance instead of the
  code-quality gate, by the manuscript reviewer instead of the code reviewer.
"""

from __future__ import annotations

from collections.abc import Iterable

from sati.intent import READ_ONLY_INTENTS, Intent
from sati.models import Complexity, Selection
from sati.policy import ACADEMIC_VERIFIER
from sati.registry import AgentRegistry

ACADEMIC_DOMAIN = "academic"
RESEARCHER = "academic-researcher"
EDITOR = "manuscript-editor"
REVIEWER = ACADEMIC_VERIFIER
# Words that say the work is academic without naming a task (tokens from the analyzer).
ACADEMIC_CONTEXT = frozenset(
    "dissertation dissertations thesis theses manuscript msc phd journal-paper "
    "research-paper literature-review".split())
# A match here means the request is about building software, not writing about research.
CODE_DOMAINS = frozenset({"frontend", "backend", "mobile", "devops", "data"})
# Field specialists who may advise an academic plan; they never edit in one.
ADVISORY_DOMAINS = frozenset({"ai", "architecture", "security", "design"})
COPY_EDIT_TRIGGERS = frozenset("proofread proofreading copy-edit copyedit".split())
# A plan this size (e.g. research, writing and review) needs the medium turn limit.
MEDIUM_PLAN_SIZE = 3

ACADEMIC_GATE_CRITERIA: tuple[str, ...] = (
    "Fidelity: every finding, number, method and conclusion in the manuscript matches the "
    "original dissertation, or its change was approved and is recorded in "
    "manuscript/CHANGELOG.md.",
    "Attribution: every claim taken from the literature is cited, every in-text citation is "
    "in the reference list and every listed reference is cited, and no reference was added "
    "without verification.",
    "Compliance: the manuscript meets the target journal's recorded checklist (structure, "
    "word limit, reference style, required declarations such as AI use and data "
    "availability).",
)


def is_academic_request(registry: AgentRegistry, agent_ids: Iterable[str],
                        tokens: frozenset[str]) -> bool:
    """Academic agents matched, or academic words used, and no software-building agent."""
    domains = {registry.get(a).domain for a in agent_ids}
    if domains & CODE_DOMAINS:
        return False
    return ACADEMIC_DOMAIN in domains or bool(tokens & ACADEMIC_CONTEXT)


def is_academic_plan(registry: AgentRegistry, agent_ids: Iterable[str]) -> bool:
    """An academic agent and no software-building one: a mixed plan stays a code plan
    (review: it would otherwise skip the Master's test runs and send fixes to the editor)."""
    domains = {registry.get(a).domain for a in agent_ids}
    return ACADEMIC_DOMAIN in domains and not domains & CODE_DOMAINS


def writers(agent_ids: Iterable[str]) -> frozenset[str]:
    """The agents of an academic plan that may edit files: only the editor."""
    return frozenset(agent_ids) & {EDITOR}


def _copy_edit_only(chosen: dict[str, str], tokens: frozenset[str]) -> bool:
    academic = {a for a in chosen if a in (RESEARCHER, EDITOR, REVIEWER)}
    return bool(tokens & COPY_EDIT_TRIGGERS) and academic <= {EDITOR}


def academic_selection(
    registry: AgentRegistry, chosen: dict[str, str], intent: Intent, tokens: frozenset[str],
) -> tuple[tuple[Selection, ...], Complexity]:
    """The academic counterpart of ``analyzer.apply_selection_policy``."""
    kept = {a: why for a, why in chosen.items()
            if registry.get(a).domain in ADVISORY_DOMAINS | {ACADEMIC_DOMAIN}}

    def add(agent_id: str, reason: str) -> None:
        kept.setdefault(agent_id, reason)

    if intent in READ_ONLY_INTENTS:
        if not kept:
            add(RESEARCHER, "academic question: assesses the research")
    else:
        add(EDITOR, "academic change: writes the manuscript")
        if not _copy_edit_only(kept, tokens):
            add(REVIEWER, "every written change is peer reviewed")
    ordered = [s for s in registry.all() if s.agent_id in kept]
    complexity = Complexity.MEDIUM if len(ordered) >= MEDIUM_PLAN_SIZE else Complexity.LOW
    return tuple(Selection(s.agent_id, kept[s.agent_id]) for s in ordered), complexity
