"""Human approval gate for sensitive actions. REVIEW mode is the default."""

from __future__ import annotations

import logging
from typing import Callable, Protocol

from sati.models import OperatingMode, SensitiveAction

logger = logging.getLogger(__name__)

A = SensitiveAction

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


class ApprovalGate:
    def __init__(self, mode: OperatingMode, approver: Approver):
        self.mode = mode
        self._approver = approver

    def check(
        self, agent_id: str, actions: tuple[SensitiveAction, ...], context: str
    ) -> tuple[bool, str]:
        """Return (allowed, explanation). AUTO mode allows but records it."""
        if not actions:
            return True, ""
        if self.mode == OperatingMode.AUTO:
            return True, f"auto-approved: {', '.join(a.value for a in actions)}"
        for action in actions:
            if not self._approver.approve(agent_id, action, context):
                return False, f"human approval denied for {action.value}"
        return True, f"approved: {', '.join(a.value for a in actions)}"
