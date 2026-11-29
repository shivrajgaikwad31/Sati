"""Optimisation Dashboard: a terminal view and a JSON export of run metrics."""

from __future__ import annotations

import json
from pathlib import Path

from sati.models import OrchestrationReport

RULE = "-" * 78


def build_metrics(report: OrchestrationReport, services) -> dict:
    """Combine monitor, budget, cache and controller figures for one run."""
    cache = services.cache
    data = services.monitor.summary(cache.hit_rate if cache else 0.0)
    data["budget"] = services.resources.budget.snapshot()
    data["model_calls"] = services.controller.calls_made
    data["peak_concurrency"] = services.controller.peak_concurrency
    data["cache"] = {"enabled": cache is not None, "entries": len(cache) if cache else 0,
                     "hits": cache.hits if cache else 0, "misses": cache.misses if cache else 0}
    data["agents"] = {r.agent_id: {"state": r.state.value, "attempts": r.attempts}
                      for r in report.runs}
    return data


def render(metrics: dict) -> str:
    t, b, s = metrics["totals"], metrics["budget"], metrics["savings"]
    limit = b["spend_limit_usd"]
    lines = [
        RULE, f"OPTIMISATION DASHBOARD - project: {metrics['project']}", RULE,
        f"Tokens        in {t['input_tokens']:,}  out {t['output_tokens']:,}  "
        f"cache-read {t['cache_read_tokens']:,}  cache-write {t['cache_write_tokens']:,}",
        f"Budget        used {b['used_tokens']:,} of {b['total_tokens']:,} "
        f"(reserve for essential checks {b['reserve_tokens']:,})",
        f"Spend         ${b['spent_usd']:.4f}" + (f" of ${limit:.2f} limit" if limit else ""),
        f"Model calls   {metrics['model_calls']}  failed {t['failures']}  retries {t['retries']}"
        f"  peak concurrency {metrics['peak_concurrency']}",
        f"Cache         hit rate {metrics['cache_hit_rate']:.0%}  "
        f"({metrics['cache']['hits']} hits / {metrics['cache']['misses']} misses)",
        f"Savings       {s['tokens_from_cache']:,} tokens and ${s['usd_from_cache']:.4f} "
        f"from cache; ${s['usd_from_routing']:.4f} from model routing",
        RULE, f"{'agent':<36}{'model':<20}{'calls':>6}{'tokens':>10}{'cost $':>10}{'sec':>8}",
    ]
    for agent_id, u in metrics["per_agent"].items():
        tokens = u["input_tokens"] + u["output_tokens"] + u["cache_read_tokens"] + u["cache_write_tokens"]
        model = ",".join(m.replace("claude-", "") for m in u["models"]) or "cache"
        lines.append(f"{agent_id:<36}{model:<20}{u['calls']:>6}{tokens:>10,}"
                     f"{u['cost_usd']:>10.4f}{u['seconds']:>8.1f}")
    if metrics["per_model"]:
        lines += [RULE, "Calls by provider/model"]
        for model, m in metrics["per_model"].items():
            lines.append(f"  {model:<34} calls {int(m['calls']):>3}  "
                         f"tokens {int(m['input_tokens'] + m['output_tokens']):>9,}  "
                         f"${m['cost_usd']:.4f}  failed {int(m['failures'])}")
    lines.append(RULE)
    return "\n".join(lines)


def write_json(metrics: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
