"""Token Budget Manager: estimates, per-agent grants, a protected reserve, spend limits.

A part of the budget is reserved for essential agents (testing, security,
review, requirements). Non-essential agents can never spend that reserve, so a
budget squeeze stops optional work first instead of silently dropping checks.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Protocol

from sati.models import ModelTier

CHARS_PER_TOKEN = 3.5  # conservative: overestimates rather than underestimates


@dataclass(frozen=True)
class SessionOverhead:
    """Input an executor's session adds beyond the agent prompt, per call.

    Split by cache reads and writes, because that is how it is billed: a
    multi-turn session re-reads its cached context on every tool turn.
    """

    cache_read: int = 0
    cache_write: int = 0

    @property
    def total(self) -> int:
        return self.cache_read + self.cache_write


NO_OVERHEAD = SessionOverhead()
EXPECTED_OUTPUT_TOKENS = {ModelTier.DEEP: 8_000, ModelTier.STANDARD: 4_000, ModelTier.LIGHT: 1_500}
MAX_OUTPUT_TOKENS = 32_000
DEFAULT_RESERVE_RATIO = 0.2


class TokenCounter(Protocol):
    name: str

    def count(self, system: str, prompt: str, model: str) -> int: ...


class HeuristicTokenCounter:
    """Provider-neutral estimate. Replaced by ClaudeTokenCounter when exact counts are wanted."""

    name = "heuristic"

    def count(self, system: str, prompt: str, model: str) -> int:
        return math.ceil((len(system) + len(prompt)) / CHARS_PER_TOKEN)


@dataclass(frozen=True)
class Grant:
    agent_id: str
    input_tokens: int
    output_tokens: int  # expected output
    max_output_tokens: int  # hard cap passed to the model call
    essential: bool
    override: bool = False
    estimated_cost_usd: float = 0.0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class TokenBudgetManager:
    def __init__(
        self,
        total_tokens: int,
        reserve_ratio: float = DEFAULT_RESERVE_RATIO,
        spend_limit_usd: float | None = None,
    ):
        if total_tokens < 1:
            raise ValueError("token_budget must be positive")
        if not 0 <= reserve_ratio < 1:
            raise ValueError("reserve_ratio must be in [0, 1)")
        if spend_limit_usd is not None and spend_limit_usd <= 0:
            raise ValueError("spend_limit_usd must be positive")
        self.total = total_tokens
        self.reserve = int(total_tokens * reserve_ratio)
        self.spend_limit_usd = spend_limit_usd
        self._used = 0
        self._essential_used = 0
        self._outstanding = 0
        self._essential_outstanding = 0
        self._spent_usd = 0.0
        self._outstanding_usd = 0.0
        self._lock = threading.Lock()

    # -------------------------------------------------------------- state
    @property
    def used(self) -> int:
        return self._used

    @property
    def remaining(self) -> int:
        return max(0, self.total - self._used)

    @property
    def exhausted(self) -> bool:
        return self._used >= self.total

    @property
    def spent_usd(self) -> float:
        return self._spent_usd

    # --------------------------------------------------------- allocation
    def request(
        self, agent_id: str, input_tokens: int, output_tokens: int, *,
        essential: bool, override: bool = False, estimated_cost_usd: float = 0.0,
    ) -> Grant | None:
        """Grant tokens for one call, or None if it would breach budget or reserve.

        ``override`` (only after human approval) grants beyond the budget.
        """
        with self._lock:
            available = self.total - self._used - self._outstanding
            protected = 0 if essential else max(
                0, self.reserve - self._essential_used - self._essential_outstanding)
            headroom = available - protected - input_tokens
            if not override and headroom < output_tokens:
                return None
            cap = MAX_OUTPUT_TOKENS if override else min(MAX_OUTPUT_TOKENS, headroom)
            grant = Grant(agent_id, input_tokens, output_tokens, max(output_tokens, cap),
                          essential, override, estimated_cost_usd)
            self._outstanding += grant.total
            self._outstanding_usd += estimated_cost_usd
            if essential:
                self._essential_outstanding += grant.total
            return grant

    def settle(self, grant: Grant, actual_tokens: int, cost_usd: float = 0.0) -> None:
        """Release a grant and book what was actually spent."""
        with self._lock:
            self._outstanding -= grant.total
            self._outstanding_usd -= grant.estimated_cost_usd
            if grant.essential:
                self._essential_outstanding -= grant.total
                self._essential_used += actual_tokens
            self._used += actual_tokens
            self._spent_usd += cost_usd

    def record(self, input_tokens: int, output_tokens: int, cost_usd: float = 0.0) -> None:
        """Book spend that had no grant (kept for the original ResourceManager API)."""
        with self._lock:
            self._used += input_tokens + output_tokens
            self._spent_usd += cost_usd

    def would_exceed_spend(self, estimated_cost_usd: float) -> bool:
        """Counts spend so far and the estimated cost of calls still in flight."""
        if self.spend_limit_usd is None:
            return False
        committed = self._spent_usd + self._outstanding_usd
        return committed + estimated_cost_usd > self.spend_limit_usd

    def raise_spend_limit(self, amount_usd: float) -> None:
        """Lift the limit by one approved overrun, so later overruns need approval too."""
        if self.spend_limit_usd is not None:
            with self._lock:
                committed = self._spent_usd + self._outstanding_usd
                # Exactly enough for the approved call: no slack for later calls.
                self.spend_limit_usd = max(self.spend_limit_usd, committed + amount_usd)

    def snapshot(self) -> dict[str, float | int | None]:
        return {
            "total_tokens": self.total, "used_tokens": self._used,
            "remaining_tokens": self.remaining, "reserve_tokens": self.reserve,
            "essential_used_tokens": self._essential_used,
            "spent_usd": round(self._spent_usd, 6), "spend_limit_usd": self.spend_limit_usd,
        }
