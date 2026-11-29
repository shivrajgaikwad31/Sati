"""Token and API Cost Monitoring, with an audit log of resource decisions."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class AgentUsage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    failures: int = 0
    retries: int = 0
    cache_hits: int = 0
    models: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AuditEvent:
    timestamp: str
    kind: str
    agent_id: str
    detail: str


class UsageMonitor:
    def __init__(self, project: str = "default"):
        self.project = project
        self._agents: dict[str, AgentUsage] = defaultdict(AgentUsage)
        self._models: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.audit_log: list[AuditEvent] = []
        self.saved_tokens = 0
        self.saved_cache_usd = 0.0
        self.saved_routing_usd = 0.0
        self.peak_concurrency = 0

    def audit(self, kind: str, agent_id: str, detail: str) -> None:
        self.audit_log.append(AuditEvent(
            datetime.now(timezone.utc).isoformat(timespec="seconds"), kind, agent_id, detail))

    def record_call(self, agent_id: str, provider: str, model: str, *, input_tokens: int,
                    output_tokens: int, cache_read: int, cache_write: int, cost_usd: float,
                    baseline_cost_usd: float, seconds: float, failed: bool) -> None:
        usage = self._agents[agent_id]
        usage.calls += 1
        usage.input_tokens += input_tokens
        usage.output_tokens += output_tokens
        usage.cache_read_tokens += cache_read
        usage.cache_write_tokens += cache_write
        usage.cost_usd += cost_usd
        usage.seconds += seconds
        usage.failures += int(failed)
        if model not in usage.models:
            usage.models.append(model)
        per_model = self._models[f"{provider}/{model}"]
        per_model["calls"] += 1
        per_model["input_tokens"] += input_tokens + cache_read + cache_write
        per_model["output_tokens"] += output_tokens
        per_model["cost_usd"] += cost_usd
        per_model["failures"] += int(failed)
        self.saved_routing_usd += max(0.0, baseline_cost_usd - cost_usd)

    def record_cache_hit(self, agent_id: str, saved_tokens: int, saved_usd: float) -> None:
        self._agents[agent_id].cache_hits += 1
        self.saved_tokens += saved_tokens
        self.saved_cache_usd += saved_usd

    def record_retry(self, agent_id: str) -> None:
        self._agents[agent_id].retries += 1

    def summary(self, cache_hit_rate: float = 0.0) -> dict:
        agents = {a: asdict(u) for a, u in self._agents.items()}
        totals = {k: sum(u[k] for u in agents.values())
                  for k in ("calls", "input_tokens", "output_tokens", "cache_read_tokens",
                            "cache_write_tokens", "cost_usd", "failures", "retries", "cache_hits")}
        return {
            "project": self.project,
            "totals": totals,
            "per_agent": agents,
            "per_model": {m: dict(v) for m, v in self._models.items()},
            "cache_hit_rate": round(cache_hit_rate, 4),
            "peak_concurrency": self.peak_concurrency,
            "savings": {"tokens_from_cache": self.saved_tokens,
                        "usd_from_cache": round(self.saved_cache_usd, 6),
                        "usd_from_routing": round(self.saved_routing_usd, 6)},
            "audit_log": [asdict(e) for e in self.audit_log],
        }
