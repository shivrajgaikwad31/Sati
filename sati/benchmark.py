"""Before/after token benchmark (simulated, deterministic, no API calls).

    python -m sati.benchmark

A SimulatedExecutor charges each agent the input tokens of the exact prompt the
platform would send (system + user prompt, via the heuristic counter) plus a
fixed output size per tier, and returns a realistically long summary. Output
size is identical in both configurations, so the measured difference comes
only from context handling, model routing and caching.

"Before" reproduces the original platform: every finished agent's summary
forwarded at up to 1,500 characters (last 12), fixed tier-to-model routing, no
cache. It cannot measure answer quality; that needs real model runs.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.budget import EXPECTED_OUTPUT_TOKENS, HeuristicTokenCounter
from sati.cache import ResultCache
from sati.communication import CommunicationOptimiser
from sati.context import ContextManager
from sati.execution import ExecutionController
from sati.executors import AgentTask
from sati.models import ExecutionResult, OperatingMode
from sati.monitoring import UsageMonitor
from sati.orchestrator import MasterOrchestrator
from sati.prompts import agent_system_prompt, agent_user_prompt
from sati.registry import AgentRegistry
from sati.resources import ResourceManager
from sati.routing import ModelRouter
from sati.services import PlatformServices

SUMMARY_SENTENCE = ("The {name} reviewed the request, the agreed design and the upstream "
                    "findings, applied the necessary changes within its remit and recorded "
                    "the decisions, risks and follow-up items for the next stage. ")
SUMMARY_REPEATS = 6  # ~1,200 characters: a typical unconstrained model summary

SCENARIOS = (
    "Add Google authentication to my existing React and FastAPI application.",
    "Build a new web application for booking yoga classes",
    "Fix the slow SQL query in the orders report",
    "Write the changelog and release notes for version 2.1",
)


class SimulatedExecutor:
    name = "simulated"

    def __init__(self) -> None:
        self._counter = HeuristicTokenCounter()

    def execute(self, task: AgentTask) -> ExecutionResult:
        spec = task.spec
        tokens_in = self._counter.count(agent_system_prompt(spec), agent_user_prompt(task),
                                        task.model)
        return ExecutionResult(
            summary=SUMMARY_SENTENCE.format(name=spec.name) * SUMMARY_REPEATS,
            deliverable=f"{spec.name} deliverable",
            input_tokens=tokens_in,
            output_tokens=EXPECTED_OUTPUT_TOKENS[spec.tier],
        )


def baseline_services() -> PlatformServices:
    """The original behaviour, expressed with the same services."""
    resources = ResourceManager(router=ModelRouter(adaptive=False))
    context = ContextManager(CommunicationOptimiser(digest_chars=1_500),
                             relevance_filter=False, max_items=12)
    return PlatformServices(resources, context,
                            ExecutionController(resources.max_concurrency, backoff_base=0),
                            UsageMonitor("baseline"), HeuristicTokenCounter(), cache=None)


def optimised_services(cache: ResultCache) -> PlatformServices:
    services = PlatformServices.create(ResourceManager(), backoff_base=0.0, project="optimised")
    services.cache = cache
    return services


@dataclass(frozen=True)
class Measurement:
    tokens: int
    input_tokens: int
    cost_usd: float
    agents_completed: int


def measure(registry: AgentRegistry, request: str, services: PlatformServices) -> Measurement:
    orchestrator = MasterOrchestrator(
        registry, HeuristicAnalyzer(registry), SimulatedExecutor(),
        # Simulated executor: nothing is deployed or deleted, so nothing needs a human.
        ApprovalGate(OperatingMode.AUTO, DenyAllApprover(), always_ask=frozenset()),
        services=services)
    report = orchestrator.run(request)
    completed = sum(1 for r in report.runs if r.state.value == "COMPLETED")
    budget = services.resources.budget
    input_tokens = services.monitor.summary()["totals"]["input_tokens"]
    return Measurement(budget.used, input_tokens, budget.spent_usd, completed)


def run_benchmark() -> list[tuple[str, Measurement, Measurement, Measurement]]:
    registry = AgentRegistry.default()
    rows = []
    for request in SCENARIOS:
        before = measure(registry, request, baseline_services())
        cache = ResultCache()
        cold = measure(registry, request, optimised_services(cache))
        warm = measure(registry, request, optimised_services(cache))
        rows.append((request, before, cold, warm))
    return rows


def _pct(before: float, after: float) -> str:
    return f"{(1 - after / before) * 100:5.1f}%" if before else "  n/a"


def main() -> int:
    out = sys.stdout.write
    out(f"{'scenario':<40}{'input before':>13}{'after':>8}{'saved':>7}"
        f"{'all before':>11}{'after':>8}{'saved':>7}{'$ before':>9}{'$ after':>8}"
        f"{'saved':>7}{'repeat':>7}\n")
    totals = [0.0] * 6
    for request, before, cold, warm in run_benchmark():
        assert before.agents_completed == cold.agents_completed, "quality gate: same agents"
        out(f"{request[:38]:<40}{before.input_tokens:>13,}{cold.input_tokens:>8,}"
            f"{_pct(before.input_tokens, cold.input_tokens):>7}"
            f"{before.tokens:>11,}{cold.tokens:>8,}{_pct(before.tokens, cold.tokens):>7}"
            f"{before.cost_usd:>9.4f}{cold.cost_usd:>8.4f}"
            f"{_pct(before.cost_usd, cold.cost_usd):>7}{warm.tokens:>7,}\n")
        for i, value in enumerate((before.input_tokens, cold.input_tokens, before.tokens,
                                   cold.tokens, before.cost_usd, cold.cost_usd)):
            totals[i] += value
    ib, ia, tb, ta, cb, ca = totals
    out(f"{'TOTAL':<40}{int(ib):>13,}{int(ia):>8,}{_pct(ib, ia):>7}{int(tb):>11,}"
        f"{int(ta):>8,}{_pct(tb, ta):>7}{cb:>9.4f}{ca:>8.4f}{_pct(cb, ca):>7}\n")
    out("\n'repeat' = tokens for the identical request again with a warm cache.\n"
        "Simulated: output size is held constant, so savings are input-side only.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
