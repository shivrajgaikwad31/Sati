"""Resource allocation for one agent task, on behalf of the Master Orchestrator.

The allocator routes the model, builds relevant context, estimates tokens,
checks the cache and books spend. It only *advises*: every lifecycle change,
approval request and stop decision stays with the MasterOrchestrator.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace

from sati.budget import EXPECTED_OUTPUT_TOKENS, NO_OVERHEAD, Grant, SessionOverhead
from sati.cache import cache_key, result_from_dict, result_to_dict
from sati.executors import AgentTask
from sati.intent import READ_ONLY_INTENTS
from sati.models import EDIT_PHASES, ActivationPlan, AgentSpec, ExecutionResult, TaskAnalysis
from sati.prompts import PROMPT_VERSION, agent_system_prompt, agent_user_prompt
from sati.registry import AgentRegistry
from sati.remits import REMITS
from sati.routing import RouteDecision
from sati.services import PlatformServices


@dataclass(frozen=True)
class Prepared:
    task: AgentTask
    route: RouteDecision
    input_estimate: int
    output_estimate: int
    cache_key: str | None
    cached: ExecutionResult | None = None
    grant: Grant | None = None
    overhead: SessionOverhead = NO_OVERHEAD  # part of input_estimate, billed as cache
    edits: bool = False  # the session may edit files (more tool turns)

    @property
    def estimated_cost_usd(self) -> float:
        return self.route.profile.cost(self.input_estimate - self.overhead.total,
                                       self.output_estimate, self.overhead.cache_read,
                                       self.overhead.cache_write)


@dataclass(frozen=True)
class PlanEstimate:
    tokens: int
    cost_usd: float
    per_agent: dict[str, tuple[str, int]]  # agent -> (model, tokens)


def catalog_fingerprint(registry: AgentRegistry) -> str:
    # The analyzer prompt includes agents' own remits, so cached plans depend on them.
    rows = [(s.agent_id, s.description, s.phase.value, s.tier.value, REMITS.get(s.agent_id, ""))
            for s in registry.all()]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def _tokens(outcome: object) -> tuple[int, int, int, int]:
    return tuple(int(getattr(outcome, name, 0) or 0) for name in (  # type: ignore[return-value]
        "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"))


class ResourceAllocator:
    def __init__(self, registry: AgentRegistry, services: PlatformServices, executor_name: str,
                 read_only_overhead: SessionOverhead = NO_OVERHEAD,
                 edit_overhead: SessionOverhead = NO_OVERHEAD, edits_enabled: bool = False):
        self._registry = registry
        self.services = services
        self._executor_name = executor_name
        # Per-call context the executor adds (e.g. a Claude Code session); editing
        # sessions take many more tool turns than read-only ones.
        self._read_only_overhead = read_only_overhead
        self._edit_overhead = edit_overhead
        self._edits_enabled = edits_enabled
        self.catalog_fingerprint = catalog_fingerprint(registry)

    def _edits(self, spec: AgentSpec, read_only: bool) -> bool:
        return self._edits_enabled and spec.phase in EDIT_PHASES and not read_only

    def _overhead_for(self, spec: AgentSpec, read_only: bool) -> SessionOverhead:
        return self._edit_overhead if self._edits(spec, read_only) else self._read_only_overhead

    # -------------------------------------------------------- preparation
    def prepare(self, spec: AgentSpec, request: str, analysis: TaskAnalysis,
                request_tokens: frozenset[str],
                completed: list[tuple[AgentSpec, ExecutionResult]], attempt: int,
                notes: tuple[tuple[str, str], ...] = (), read_only: bool = False,
                criteria: tuple[str, ...] = (),
                changed_files: tuple[str, ...] = (),
                test_ownership: str = "", lessons: tuple[str, ...] = ()) -> Prepared:
        svc = self.services
        route = svc.resources.router.route(spec, analysis.complexity, attempt)
        ctx = svc.context.build(spec, request_tokens, completed)
        task = AgentTask(spec=spec, request=request, objective=analysis.objective,
                         technologies=analysis.technologies, upstream=notes + ctx.upstream,
                         model=route.profile.model, decisions=ctx.decisions, files=ctx.files,
                         provider=route.profile.provider, read_only=read_only,
                         criteria=criteria, changed_files=changed_files,
                         test_ownership=test_ownership, lessons=lessons,
                         complexity=analysis.complexity)
        system, prompt = agent_system_prompt(spec), agent_user_prompt(task)
        overhead = self._overhead_for(spec, read_only)
        estimate = svc.counter.count(system, prompt, route.profile.model) + overhead.total
        expected_out = EXPECTED_OUTPUT_TOKENS[spec.tier]
        key = None
        if svc.cache is not None:
            # Hash the exact prompts sent plus everything else that shapes the output
            # (tier sets effort and output budget), so any change is a cache miss.
            key = cache_key(kind="agent", agent=spec.agent_id, tier=spec.tier.value,
                            prompt_version=PROMPT_VERSION, system=system, prompt=prompt,
                            executor=self._executor_name, provider=route.profile.provider,
                            model=route.profile.model, context=ctx.fingerprint,
                            notes=notes, read_only=read_only)
            entry = svc.cache.get(key)
            if entry is not None:
                svc.monitor.record_cache_hit(spec.agent_id, entry.tokens, entry.cost_usd)
                svc.monitor.audit("cache_hit", spec.agent_id,
                                  f"reused result ({entry.tokens} tokens, ${entry.cost_usd:.4f})")
                return Prepared(task, route, estimate, expected_out, key,
                                cached=result_from_dict(entry.payload), overhead=overhead)
        return Prepared(task, route, estimate, expected_out, key, overhead=overhead,
                        edits=self._edits(spec, read_only))

    def reserve(self, prepared: Prepared, *, essential: bool, override: bool = False
                ) -> Prepared | None:
        grant = self.services.resources.budget.request(
            prepared.task.spec.agent_id, prepared.input_estimate, prepared.output_estimate,
            essential=essential, override=override,
            estimated_cost_usd=prepared.estimated_cost_usd)
        if grant is None:
            return None
        self.services.monitor.audit(
            "allocation", grant.agent_id,
            f"model {prepared.route.profile.model} ({prepared.route.reason}); "
            f"granted ~{grant.input_tokens} in / {grant.output_tokens} out, "
            f"cap {grant.max_output_tokens}" + ("; approved overrun" if override else ""))
        task = replace(prepared.task, max_output_tokens=grant.max_output_tokens)
        return replace(prepared, task=task, grant=grant)

    # ---------------------------------------------------------- accounting
    def settle(self, prepared: Prepared, outcome: object, seconds: float) -> tuple[int, int]:
        """Book actual spend (success or failure). Returns (input incl. cache, output)."""
        if prepared.cached is not None:
            return 0, 0
        svc = self.services
        tokens_in, tokens_out, cache_read, cache_write = _tokens(outcome)
        if isinstance(outcome, Exception) and not (tokens_in or tokens_out or cache_read):
            # No usage reported (for example a mid-stream API error): charge the
            # estimated input so the budget errs on the safe side.
            tokens_in = prepared.input_estimate
            svc.monitor.audit("estimated_charge", prepared.task.spec.agent_id,
                              f"no usage reported for failed call; charged ~{tokens_in} input")
        profile = prepared.route.profile
        cost = profile.cost(tokens_in, tokens_out, cache_read, cache_write)
        baseline = svc.resources.router.baseline().cost(tokens_in, tokens_out,
                                                        cache_read, cache_write)
        total = tokens_in + tokens_out + cache_read + cache_write
        if prepared.grant is not None:
            svc.resources.budget.settle(prepared.grant, total, cost)
        else:
            svc.resources.budget.record(tokens_in + cache_read + cache_write, tokens_out, cost)
        svc.monitor.record_call(
            prepared.task.spec.agent_id, profile.provider, profile.model,
            input_tokens=tokens_in, output_tokens=tokens_out, cache_read=cache_read,
            cache_write=cache_write, cost_usd=cost, baseline_cost_usd=baseline,
            seconds=seconds, failed=isinstance(outcome, Exception))
        return tokens_in + cache_read + cache_write, tokens_out

    def store(self, prepared: Prepared, result: ExecutionResult) -> None:
        """Cache an accepted result (never blocked, failed or already-cached ones)."""
        cache = self.services.cache
        # Results with file changes depend on the project state: never reuse them.
        if (cache is None or prepared.cache_key is None or result.from_cache
                or result.changes):
            return
        cost = prepared.route.profile.cost(result.input_tokens, result.output_tokens,
                                           result.cache_read_tokens, result.cache_write_tokens)
        cache.put(prepared.cache_key, result_to_dict(result), model=prepared.route.profile.model,
                  tokens=result.total_tokens, cost_usd=cost)

    # ----------------------------------------------------------- estimates
    def estimate_plan(self, plan: ActivationPlan) -> PlanEstimate:
        """Rough upfront estimate: prompt size, expected upstream digests, expected output."""
        svc = self.services
        digest_tokens = svc.context.comms.digest_chars / 3.5
        per_agent: dict[str, tuple[str, int]] = {}
        total, cost, earlier = 0, 0.0, 0
        read_only = plan.analysis.intent in READ_ONLY_INTENTS
        for stage in plan.stages:
            for agent_id in stage.agent_ids:
                spec = self._registry.get(agent_id)
                route = svc.resources.router.route(spec, plan.analysis.complexity)
                task = AgentTask(spec, plan.analysis.objective, plan.analysis.objective,
                                 plan.analysis.technologies, (), route.profile.model)
                tokens_in = svc.counter.count(agent_system_prompt(spec), agent_user_prompt(task),
                                              route.profile.model)
                tokens_in += int(min(earlier, svc.context.max_items) * digest_tokens)
                overhead = self._overhead_for(spec, read_only)
                tokens_out = EXPECTED_OUTPUT_TOKENS[spec.tier]
                per_agent[agent_id] = (route.profile.model,
                                       tokens_in + overhead.total + tokens_out)
                total += tokens_in + overhead.total + tokens_out
                cost += route.profile.cost(tokens_in, tokens_out, overhead.cache_read,
                                           overhead.cache_write)
            earlier += len(stage.agent_ids)
        return PlanEstimate(total, cost, per_agent)
