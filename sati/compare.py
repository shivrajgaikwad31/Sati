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
from sati.audit import _own_words, build_request, write_samples
from sati.claude_code import WEB_AGENTS
from sati.executors import AgentTask, ExecutionError, Executor
from sati.judge import Judge, format_output
from sati.models import AgentSpec, ExecutionResult, ModelTier, Phase
from sati.registry import AgentRegistry

RESULTS_FILE = "compare.json"
COMPARE_MODEL = "claude-sonnet-5-5"  # both sides, so the model is not the difference
ERROR_CHARS = 400
ANSWER_CHARS = 12_000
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


def _specialist_first(key: str) -> bool:
    """Fixed per task and repeat, different across them, so a position bias cancels."""
    return hashlib.sha256(key.encode()).digest()[0] % 2 == 0


def _key(agent_id: str, repeat: int) -> str:
    """Repeat 0 keeps the plain agent id, so earlier result files still load."""
    return agent_id if repeat == 0 else f"{agent_id}#{repeat}"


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
        # Lines copied from the task do not count (academic run 1 scored quoted text).
        record["defects"] = list(academic_bench.defects_found(
            _own_words(spec, _text(outcome))))
        if spec.agent_id == "manuscript-editor":  # both sides got the editor's task
            record["fidelity_problems"] = list(academic_bench.fidelity_problems(
                outcome.deliverable))
        # Kept so a score can be checked later (academic run 1 could not be).
        record["answer"] = _text(outcome)[:ANSWER_CHARS]
    return record


def _text(outcome: ExecutionResult) -> str:
    return format_output(outcome.summary, outcome.deliverable, outcome.findings)


def compare_one(spec: AgentSpec, executor: Executor, judge: Judge,
                repeat: int = 0) -> dict[str, Any]:
    request = neutral_request(spec)
    sides = {"specialist": _run_side(spec, request, executor),
             "generic": _run_side(generic_for(spec), request, executor)}
    record: dict[str, Any] = {
        "agent_id": spec.agent_id, "repeat": repeat, "domain": spec.domain,
        "model": COMPARE_MODEL,
        "tested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **{name: _side_record(spec, outcome) for name, outcome in sides.items()},
    }
    failed = [name for name, outcome in sides.items() if isinstance(outcome, str)]
    if failed:
        others = [name for name in sides if name not in failed]
        return {**record, "winner": others[0] if others else "none",
                "reason": f"{', '.join(failed)} failed to answer"}
    order = (("specialist", "generic") if _specialist_first(_key(spec.agent_id, repeat))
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


def _record_key(record: dict[str, Any]) -> str:
    return _key(record["agent_id"], record.get("repeat", 0))


def run_compare(registry: AgentRegistry, executor: Executor, judge: Judge, out_dir: Path,
                agents: Sequence[str] = COMPARE_AGENTS, concurrency: int = 2,
                log: Callable[[str], None] = print, repeats: int = 1
                ) -> list[dict[str, Any]]:
    """Compare each agent ``repeats`` times, skipping runs already judged; save after each."""
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    out_dir.mkdir(parents=True, exist_ok=True)
    write_samples(out_dir)
    keys = [_key(a, r) for a in agents for r in range(repeats)]
    done = {_record_key(r): r for r in load_compare(out_dir)
            if r.get("winner") not in ("none", "unjudged")}
    todo = [(a, r) for a in agents for r in range(repeats) if _key(a, r) not in done]
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {_key(a, r): pool.submit(compare_one, registry.get(a), executor, judge, r)
                   for a, r in todo}
        for key, future in futures.items():
            done[key] = future.result()
            _save(out_dir, [done[k] for k in keys if k in done])
            log(f"  {done[key]['winner']:<10} {key}")
    return [done[k] for k in keys if k in done]


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


# The agreed keep rule (academic publication audit, Deliverable 6): better on judge score
# or on seeded-defect recall, at most this many times the generic's tokens, and for
# the editor a faithful rewrite every time. Fabrication is read from the judge's reasons.
TOKEN_LIMIT = 1.15


def _side_recall(runs: list[dict[str, Any]], side: str, expected: frozenset[str]) -> float:
    return _mean([len(expected & set(r[side].get("defects", ()))) / len(expected)
                  for r in runs])


def _faithful(runs: list[dict[str, Any]], side: str) -> int:
    return sum(not r[side]["fidelity_problems"] for r in runs
               if "fidelity_problems" in r[side])


def agent_summary(agent_id: str, runs: list[dict[str, Any]]) -> dict[str, Any]:
    """One agent's runs measured against the keep rule."""
    judged = [r for r in runs if "score" in r["specialist"] and "score" in r["generic"]]
    spec_score = _mean([r["specialist"]["score"]["mean"] for r in judged])
    gen_score = _mean([r["generic"]["score"]["mean"] for r in judged])
    gen_tokens = _mean([r["generic"]["tokens"] for r in runs])
    ratio = _mean([r["specialist"]["tokens"] for r in runs]) / gen_tokens if gen_tokens else 0.0
    expected = academic_bench.EXPECTED_DEFECTS.get(agent_id)
    recall = ((_side_recall(runs, "specialist", expected), _side_recall(runs, "generic", expected))
              if expected else None)
    better = spec_score > gen_score or (recall is not None and recall[0] > recall[1])
    fidelity = None
    if any("fidelity_problems" in r["specialist"] for r in runs):
        fidelity = (_faithful(runs, "specialist"), _faithful(runs, "generic"))
    passes = (bool(judged) and better and ratio <= TOKEN_LIMIT
              and (fidelity is None or fidelity[0] == len(runs)))
    return {"agent_id": agent_id, "runs": len(runs), "judged": len(judged),
            "wins": sum(r["winner"] == "specialist" for r in runs),
            "spec_score": spec_score, "gen_score": gen_score, "token_ratio": ratio,
            "recall": recall, "fidelity": fidelity, "passes": passes}


def _summary_lines(records: Sequence[dict[str, Any]]) -> list[str]:
    by_agent: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        by_agent.setdefault(r["agent_id"], []).append(r)
    lines = ["", f"{'per agent':22} {'runs':>4} {'wins':>4} {'spec':>5} {'gen':>5} "
             f"{'tok x':>6} {'recall s/g':>11} {'faithful s/g':>12}  keep rule"]
    for agent_id, runs in by_agent.items():
        a = agent_summary(agent_id, runs)
        recall = "-" if a["recall"] is None else f"{a['recall'][0]:.2f}/{a['recall'][1]:.2f}"
        fidelity = "-" if a["fidelity"] is None else f"{a['fidelity'][0]}/{a['fidelity'][1]}"
        lines.append(f"{agent_id:22} {a['runs']:>4} {a['wins']:>4} {a['spec_score']:>5.2f} "
                     f"{a['gen_score']:>5.2f} {a['token_ratio']:>6.2f} {recall:>11} "
                     f"{fidelity:>12}  {'pass' if a['passes'] else 'fail'}")
    return lines


def render_compare(records: Sequence[dict[str, Any]]) -> str:
    if not records:
        return "no comparisons yet\n"
    lines = [f"{'agent':22} {'domain':18} {'winner':10} {'spec':>5} {'gen':>5} "
             f"{'spec tok':>9} {'gen tok':>8}"]
    for r in records:
        spec, gen = r["specialist"], r["generic"]
        lines.append(f"{_record_key(r):22} {r['domain']:18} {r['winner']:10} "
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
    if any(r.get("repeat", 0) or r["domain"] == academic_bench.ACADEMIC_DOMAIN
           for r in records):
        lines += _summary_lines(records)
    return "\n".join(lines) + "\n"
