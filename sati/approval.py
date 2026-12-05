"""Human approval gate for sensitive actions. REVIEW mode is the default."""

from __future__ import annotations

import logging
from enum import Enum
from typing import Callable, Protocol

from sati.intent import READ_ONLY_INTENTS
from sati.models import ActivationPlan, OperatingMode, SensitiveAction

logger = logging.getLogger(__name__)

A = SensitiveAction

# Round-3 review: AUTO mode approved production deployment, destructive database
# work, payments and outbound messages. These cannot be undone, so a human is
# always asked, in every mode. With no human present they are denied.
IRREVERSIBLE_ACTIONS = frozenset({A.PRODUCTION_DEPLOYMENT, A.DESTRUCTIVE_DB_OPERATION,
                                  A.FINANCIAL_TRANSACTION, A.EXTERNAL_COMMUNICATION})
# Also asked in AUTO mode: the Master runs the test command unsandboxed, so a changed
# conftest.py, package.json script or CI file is code the Master would execute. A
# changed research finding is the author's call alone (academic publication audit).
ALWAYS_ASK = IRREVERSIBLE_ACTIONS | {A.EXECUTION_CONFIG_CHANGE, A.RESEARCH_CONTENT_CHANGE}


class Risk(str, Enum):
    """How much human oversight a plan needs before it starts."""

    LOW = "low"  # read-only: runs without asking
    MEDIUM = "medium"  # code changes, checked by tests, review and acceptance criteria
    HIGH = "high"  # includes an agent whose activation needs approval
    IRREVERSIBLE = "irreversible"  # deploys, destroys data, pays or contacts outsiders

# Agents whose very activation implies a sensitive action.
AGENT_SENSITIVITY: dict[str, tuple[SensitiveAction, ...]] = {
    "cloud-deployment-agent": (A.PRODUCTION_DEPLOYMENT,),
    "release-manager": (A.PRODUCTION_DEPLOYMENT,),
    "app-store-release-agent": (A.PRODUCTION_DEPLOYMENT, A.EXTERNAL_COMMUNICATION),
    "data-migration-agent": (A.DESTRUCTIVE_DB_OPERATION,),
    "dead-code-cleaner": (A.FILE_DELETION,),
    "legacy-modernisation-agent": (A.ARCHITECTURE_CHANGE, A.FILE_DELETION),
    "microservices-architect": (A.ARCHITECTURE_CHANGE,),
    "penetration-tester": (A.SECURITY_DECISION,),
    "secrets-manager": (A.SECURITY_DECISION,),
    "pricing-strategist": (A.FINANCIAL_TRANSACTION,),
    "cost-optimisation-agent": (A.FINANCIAL_TRANSACTION,),
}


class Approver(Protocol):
    def approve(self, agent_id: str, action: SensitiveAction, context: str) -> bool: ...


class DenyAllApprover:
    """Safe default when no human is available: nothing sensitive proceeds."""

    def approve(self, agent_id: str, action: SensitiveAction, context: str) -> bool:
        logger.warning("denied %s for %s (no human approver)", action.value, agent_id)
        return False


class ConsoleApprover:
    """Ask the human operator on the terminal."""

    def __init__(self, ask: Callable[[str], str] = input):
        self._ask = ask

    def approve(self, agent_id: str, action: SensitiveAction, context: str) -> bool:
        answer = self._ask(
            f"\n[APPROVAL] {agent_id} requests '{action.value}'.\n  {context}\n  Approve? [y/N] "
        )
        return answer.strip().lower() in {"y", "yes"}


class RecordingApprover:
    """For runs driven by another program (the /sati command): no human at the prompt.

    Actions in ``approved`` were already confirmed by the human. Every other
    request is denied and recorded, so the run can report it and be resumed
    after the human answers (``sati resume <id> --approve <action>``).
    """

    def __init__(self, approved: frozenset[SensitiveAction] = frozenset(),
                 fallback: Approver | None = None):
        """``fallback`` (e.g. a console prompt) is asked instead of recording."""
        self.approved = frozenset(approved)
        self._fallback = fallback
        self.pending: list[tuple[str, str]] = []

    def approve(self, agent_id: str, action: SensitiveAction, context: str) -> bool:
        if action in self.approved:
            return True
        if self._fallback is not None:
            return self._fallback.approve(agent_id, action, context)
        entry = (agent_id, action.value)
        if entry not in self.pending:
            self.pending.append(entry)
        logger.warning("approval needed: %s for %s", action.value, agent_id)
        return False


def assess_risk(plan: ActivationPlan) -> Risk:
    actions = {a for agent_id in plan.agent_ids for a in AGENT_SENSITIVITY.get(agent_id, ())}
    if actions & IRREVERSIBLE_ACTIONS:
        return Risk.IRREVERSIBLE
    if actions:
        return Risk.HIGH
    if plan.analysis.intent in READ_ONLY_INTENTS:
        return Risk.LOW
    return Risk.MEDIUM


class ApprovalGate:
    def __init__(self, mode: OperatingMode, approver: Approver, *,
                 always_ask: frozenset[SensitiveAction] = ALWAYS_ASK):
        """``always_ask`` is asked even in AUTO mode. Only sandboxed audits clear it."""
        self.mode = mode
        self._approver = approver
        self._always_ask = always_ask

    @property
    def pending(self) -> tuple[tuple[str, str], ...]:
        """Requests denied only because no human was present (RecordingApprover)."""
        return tuple(getattr(self._approver, "pending", ()))

    def check(
        self, agent_id: str, actions: tuple[SensitiveAction, ...], context: str
    ) -> tuple[bool, str]:
        """Return (allowed, explanation). AUTO mode allows reversible actions but records it."""
        if not actions:
            return True, ""
        to_ask = actions
        if self.mode == OperatingMode.AUTO:
            to_ask = tuple(a for a in actions if a in self._always_ask)
            if not to_ask:
                return True, f"auto-approved: {', '.join(a.value for a in actions)}"
        for action in to_ask:
            if not self._approver.approve(agent_id, action, context):
                return False, f"human approval denied for {action.value}"
        return True, f"approved: {', '.join(a.value for a in actions)}"
