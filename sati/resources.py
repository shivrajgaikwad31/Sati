"""Resource configuration owned by the Master Orchestrator.

ResourceManager keeps its original API (max_concurrency, token_budget, record,
used, exhausted, model_for) and now delegates to the Token Budget Manager and
the Cost-Aware Model Router instead of a fixed tier-to-model table.
"""

from __future__ import annotations

from sati.budget import DEFAULT_RESERVE_RATIO, TokenBudgetManager
from sati.models import ModelTier
from sati.routing import ModelRouter

DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_TOKEN_BUDGET = 2_000_000


class ResourceManager:
    def __init__(
        self,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        token_budget: int = DEFAULT_TOKEN_BUDGET,
        *,
        reserve_ratio: float = DEFAULT_RESERVE_RATIO,
        spend_limit_usd: float | None = None,
        max_model_calls: int | None = None,
        router: ModelRouter | None = None,
    ):
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        self.max_concurrency = max_concurrency
        self.max_model_calls = max_model_calls
        self.budget = TokenBudgetManager(token_budget, reserve_ratio, spend_limit_usd)
        self.router = router or ModelRouter()

    @property
    def token_budget(self) -> int:
        return self.budget.total

    def model_for(self, tier: ModelTier) -> str:
        return self.router.model_for_tier(tier)

    def record(self, input_tokens: int, output_tokens: int) -> None:
        self.budget.record(input_tokens, output_tokens)

    @property
    def used(self) -> int:
        return self.budget.used

    @property
    def exhausted(self) -> bool:
        return self.budget.exhausted
