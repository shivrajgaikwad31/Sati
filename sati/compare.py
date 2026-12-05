"""Specialist versus generic agent, judged blind (round-3 item 7).

    python -m sati compare --out audit/compare          # run (resumable)
    python -m sati compare --out audit/compare --status # results so far

Does a 202-agent roster beat one capable generic agent? For a spread of tasks,
the specialist and a generic "Software Engineer" get the same audit task, with
the role name removed, on the same model and executor. A judge model then
grades both answers without knowing which is which; the order it sees them in
is fixed per task but differs across tasks, so a first-position bias cancels.

Ten tasks is a small benchmark: it can show a large difference, not a subtle one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sati import academic_bench
from sati.audit import build_request, write_samples
from sati.claude_code import WEB_AGENTS
from sati.executors import AgentTask, ExecutionError, Executor
from sati.judge import Judge, format_output
from sati.models import AgentSpec, ExecutionResult, ModelTier, Phase
from sati.registry import AgentRegistry

RESULTS_FILE = "compare.json"
COMPARE_MODEL = "claude-sonnet-5-5"  # both sides, so the model is not the difference
ERROR_CHARS = 400
# One agent from each of ten domains, chosen for distinct kinds of work.
COMPARE_AGENTS = (
    "business-analyst", "software-architect", "ui-ux-designer", "react-developer",
    "python-developer", "prompt-engineer", "appsec-reviewer", "unit-testing-agent",
    "docker-agent", "code-review-agent",
)
GENERIC_SPEC = AgentSpec(
    agent_id="generic-engineer", name="Software Engineer", domain="generic",
    phase=Phase.BUILD, triggers=frozenset(), tier=ModelTier.STANDARD,  # set per task
    description="a capable general-purpose software engineer who takes on any software "
                "task: product, design, code, testing, security, operations and docs")
# Academic tasks get an academic generalist. It has the web exactly when the specialist
# does (the -web id is in COMPARE_WEB_AGENTS), so tools are not the difference.
ACADEMIC_GENERIC_SPEC = replace(
    GENERIC_SPEC, agent_id="generic-academic", name="Academic Assistant", domain="generic",
    description="a capable general-purpose academic assistant who takes on any research "
                "writing task: assessment, writing, editing, citation checks and peer review")
GENERIC_WEB_ID = "generic-academic-web"
COMPARE_WEB_AGENTS = WEB_AGENTS | {GENERIC_WEB_ID}
ACADEMIC_COMPARE_AGENTS = ("academic-researcher", "manuscript-editor", "citation-verifier",
                           "manuscript-reviewer")


def benchmark_agents(registry: AgentRegistry, per_domain: int) -> tuple[str, ...]:
    """``per_domain`` agents from every domain: the hand-picked ones first, then
    the rest in registry order."""
    by_domain: dict[str, list[str]] = {spec.domain: [] for spec in registry.all()}
    for agent_id in COMPARE_AGENTS:
        by_domain[registry.get(agent_id).domain].append(agent_id)
    for spec in registry.all():
        chosen = by_domain[spec.domain]
        if spec.agent_id not in chosen:
            chosen.append(spec.agent_id)
    return tuple(a for chosen in by_domain.values() for a in chosen[:per_domain])


def generic_for(spec: AgentSpec) -> AgentSpec:
    """The generic agent, in the specialist's phase (same permissions) and tier."""
    if academic_bench.is_academic(spec):
        agent_id = GENERIC_WEB_ID if spec.agent_id in WEB_AGENTS else "generic-academic"
        return replace(ACADEMIC_GENERIC_SPEC, agent_id=agent_id, phase=spec.phase,
                       tier=spec.tier)
    return replace(GENERIC_SPEC, phase=spec.phase, tier=spec.tier)


def neutral_request(spec: AgentSpec) -> str:
    """The audit task without the role name, so both sides get identical text."""
    return build_request(spec).replace(f" for the {spec.name}", "", 1)


def _specialist_first(agent_id: str) -> bool:
    return hashlib.sha256(agent_id.encode()).digest()[0] % 2 == 0


def _run_side(spec: AgentSpec, request: str, executor: Executor) -> ExecutionResult | str:
    task = AgentTask(spec=spec, request=request, objective=request, technologies=("python",),
                     upstream=(), model=COMPARE_MODEL, read_only=True)
    try:
        return executor.execute(task)
    except ExecutionError as exc:
        return str(exc)[:ERROR_CHARS] or "failed"


def _side_record(spec: AgentSpec, outcome: ExecutionResult | str) -> dict[str, Any]:
    if isinstance(outcome, str):
        return {"error": outcome, "tokens": 0, "turns": 0}
    record = {"tokens": outcome.total_tokens, "turns": outcome.turns,
              "summary": outcome.summary[:ERROR_CHARS]}
    if academic_bench.is_academic(spec):  # objective scores beside the judge's
        record["defects"] = list(academic_bench.defects_found(_text(outcome)))
        record["fidelity_problems"] = list(academic_bench.fidelity_problems(
            outcome.deliverable))
    return record


def _text(outcome: ExecutionResult) -> str:
    return format_output(outcome.summary, outcome.deliverable, outcome.findings)


def compare_one(spec: AgentSpec, executor: Executor, judge: Judge) -> dict[str, Any]:
    request = neutral_request(spec)
    sides = {"specialist": _run_side(spec, request, executor),
             "generic": _run_side(generic_for(spec), request, executor)}
    record: dict[str, Any] = {
        "agent_id": spec.agent_id, "domain": spec.domain, "model": COMPARE_MODEL,
        "tested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **{name: _side_record(spec, outcome) for name, outcome in sides.items()},
    }
    failed = [name for name, outcome in sides.items() if isinstance(outcome, str)]
    if failed:
        others = [name for name in sides if name not in failed]
        return {**record, "winner": others[0] if others else "none",
                "reason": f"{', '.join(failed)} failed to answer"}
    order = (("specialist", "generic") if _specialist_first(spec.agent_id)
             else ("generic", "specialist"))
    try:
        first, second, preferred, reason = judge.compare(
            request, _text(sides[order[0]]), _text(sides[order[1]]))
    except (ExecutionError, KeyError, ValueError) as exc:
        return {**record, "winner": "unjudged", "reason": str(exc)[:ERROR_CHARS]}
    record[order[0]]["score"] = first.as_dict()
    record[order[1]]["score"] = second.as_dict()
    winner = {"first": order[0], "second": order[1]}.get(preferred, "tie")
    return {**record, "winner": winner, "reason": reason, "judge_tokens": first.tokens,
            "specialist_shown_first": order[0] == "specialist"}


def load_compare(out_dir: Path) -> list[dict[str, Any]]:
    path = out_dir / RESULTS_FILE
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _save(out_dir: Path, records: list[dict[str, Any]]) -> None:
    tmp = out_dir / (RESULTS_FILE + ".tmp")
    tmp.write_text(json.dumps(records, indent=2), encoding="utf-8")
    tmp.replace(out_dir / RESULTS_FILE)


def run_compare(registry: AgentRegistry, executor: Executor, judge: Judge, out_dir: Path,
                agents: Sequence[str] = COMPARE_AGENTS, concurrency: int = 2,
                log: Callable[[str], None] = print) -> list[dict[str, Any]]:
    """Compare each agent not yet compared (or that failed); save after each one."""
    out_dir.mkdir(parents=True, exist_ok=True)
    write_samples(out_dir)
    done = {r["agent_id"]: r for r in load_compare(out_dir)
            if r.get("winner") not in ("none", "unjudged")}
    todo = [registry.get(a) for a in agents if a not in done]
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {s.agent_id: pool.submit(compare_one, s, executor, judge) for s in todo}
        for agent_id, future in futures.items():
            done[agent_id] = future.result()
            _save(out_dir, [done[a] for a in agents if a in done])
            log(f"  {done[agent_id]['winner']:<10} {agent_id}")
    return [done[a] for a in agents if a in done]


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def render_compare(records: Sequence[dict[str, Any]]) -> str:
    if not records:
        return "no comparisons yet\n"
    lines = [f"{'agent':22} {'domain':18} {'winner':10} {'spec':>5} {'gen':>5} "
             f"{'spec tok':>9} {'gen tok':>8}"]
    for r in records:
        spec, gen = r["specialist"], r["generic"]
        lines.append(f"{r['agent_id']:22} {r['domain']:18} {r['winner']:10} "
                     f"{spec.get('score', {}).get('mean', '-'):>5} "
                     f"{gen.get('score', {}).get('mean', '-'):>5} "
                     f"{spec['tokens']:9} {gen['tokens']:8}")
    wins = {side: sum(r["winner"] == side for r in records)
            for side in ("specialist", "generic", "tie")}
    judged = [r for r in records if "score" in r["specialist"] and "score" in r["generic"]]
    lines.append(
        f"\nspecialist wins {wins['specialist']}, generic wins {wins['generic']}, "
        f"ties {wins['tie']} (of {len(records)})")
    if judged:
        lines.append(
            f"mean score: specialist {_mean([r['specialist']['score']['mean'] for r in judged]):.2f}"
            f", generic {_mean([r['generic']['score']['mean'] for r in judged]):.2f}")
    lines.append(
        f"mean tokens: specialist {_mean([r['specialist']['tokens'] for r in records]):.0f}, "
        f"generic {_mean([r['generic']['tokens'] for r in records]):.0f}")
    return "\n".join(lines) + "\n"
