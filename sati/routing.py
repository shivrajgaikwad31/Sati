"""Cost-Aware Model Router.

Each model is described by a ModelProfile (provider, capability rank, prices).
Routing starts from the agent's tier, then adapts:

* straightforward, non-essential, non-coding work at LOW complexity drops one rank;
* a retry after failure climbs one rank (reliability over cost);
* essential agents (tests, security, review) are never downgraded.

Only models marked available are chosen; if a rank has none, the next higher
available rank is used, and an error is raised if nothing fits.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sati.models import AgentSpec, Complexity, ModelTier, Phase
from sati.policy import is_essential

TIER_RANK = {ModelTier.LIGHT: 1, ModelTier.STANDARD: 2, ModelTier.DEEP: 3}
MAX_RANK = 3


@dataclass(frozen=True)
class ModelProfile:
    provider: str
    model: str
    rank: int
    input_per_mtok: float
    output_per_mtok: float
    cache_read_per_mtok: float
    cache_write_per_mtok: float

    def cost(self, input_tokens: int, output_tokens: int,
             cache_read: int = 0, cache_write: int = 0) -> float:
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok
                + cache_read * self.cache_read_per_mtok
                + cache_write * self.cache_write_per_mtok) / 1_000_000


# First-party Anthropic list prices (USD per million tokens). Cache writes use
# the 5-minute rate (1.25x input). Haiku 5.5 prices apply to prompts <= 100K tokens.
DEFAULT_PROFILES: tuple[ModelProfile, ...] = (
    ModelProfile("anthropic", "claude-haiku-5-5", 1, 0.10, 0.50, 0.01, 0.125),
    ModelProfile("anthropic", "claude-sonnet-5-5", 2, 2.00, 10.00, 0.10, 2.50),
    ModelProfile("anthropic", "claude-opus-5-5", 3, 4.00, 20.00, 0.20, 5.00),
)


class RoutingError(RuntimeError):
    pass


@dataclass(frozen=True)
class RouteDecision:
    profile: ModelProfile
    requested_rank: int
    reason: str


class ModelRouter:
    def __init__(self, profiles: Iterable[ModelProfile] = DEFAULT_PROFILES, *,
                 adaptive: bool = True):
        self._profiles = tuple(profiles)
        if not self._profiles:
            raise RoutingError("no model profiles configured")
        self.adaptive = adaptive
        self._available = {p.model for p in self._profiles}

    def restrict_to(self, available_models: Iterable[str]) -> None:
        """Keep only models the provider confirmed are available."""
        self._available &= set(available_models)
        if not self._available:
            raise RoutingError("none of the configured models is available")

    @property
    def available_models(self) -> tuple[str, ...]:
        return tuple(p.model for p in self._profiles if p.model in self._available)

    def profile(self, model: str) -> ModelProfile:
        for p in self._profiles:
            if p.model == model:
                return p
        raise RoutingError(f"unknown model: {model}")

    def model_for_tier(self, tier: ModelTier) -> str:
        return self._pick(TIER_RANK[tier]).model

    def baseline(self) -> ModelProfile:
        """The most capable available model: what an unrouted platform would use."""
        return max((p for p in self._profiles if p.model in self._available),
                   key=lambda p: (p.rank, p.output_per_mtok))

    def route(self, spec: AgentSpec, complexity: Complexity, attempt: int = 1) -> RouteDecision:
        rank = TIER_RANK[spec.tier]
        reasons = [f"tier {spec.tier.value}"]
        if self.adaptive:
            if (complexity == Complexity.LOW and rank == 2 and not is_essential(spec)
                    and spec.phase != Phase.BUILD):
                rank = 1
                reasons.append("straightforward task: economical model")
            if attempt > 1 and rank < MAX_RANK:
                rank += 1
                reasons.append(f"attempt {attempt}: escalated for reliability")
        profile = self._pick(rank)
        if profile.rank != rank:
            reasons.append(f"rank {rank} unavailable; using {profile.model}")
        return RouteDecision(profile, rank, "; ".join(reasons))

    def _pick(self, rank: int) -> ModelProfile:
        candidates = [p for p in self._profiles if p.model in self._available and p.rank >= rank]
        if not candidates:
            raise RoutingError(f"no available model at capability rank {rank} or above")
        return min(candidates, key=lambda p: (p.rank, p.input_per_mtok + p.output_per_mtok))
