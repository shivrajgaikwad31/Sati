"""Which agents did useful work, and how many tool turns their sessions used.

The analyzer's keyword rules were tuned by adding a special case after each
audit. These records give the data instead: for each agent in each run, whether
it was planned or added mid-run, how it ended, and what it produced (files,
findings, criteria). Across runs they show agents that are selected but never
produce anything, and expertise agents asked for that no registered agent has.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from statistics import median
from typing import Any

from sati.claude_code import MAX_TURNS_BY_COMPLEXITY
from sati.models import OrchestrationReport

COUNTED = (("with_changes", "files_changed"), ("with_findings", "findings"),
           ("with_criteria", "criteria_checked"))


def usage_rows(report: OrchestrationReport) -> list[dict[str, Any]]:
    applied = dict(report.applied_by)
    rows = []
    for run in report.runs:
        result = run.result
        rows.append({
            "agent_id": run.agent_id,
            "state": run.state.value,
            "added_mid_run": run.agent_id in report.added,
            "files_changed": applied.get(run.agent_id, 0),
            "findings": len(result.findings) if result else 0,
            "criteria_checked": len(result.criteria_results) if result else 0,
            "criteria_proposed": len(result.acceptance_criteria) if result else 0,
        })
    return rows


def routing_table(history: Iterable[dict[str, Any]]
                  ) -> tuple[dict[str, dict[str, int]], Counter[str]]:
    """Per-agent totals over finished runs, and unmatched expertise requests."""
    table: dict[str, dict[str, int]] = {}
    unmatched: Counter[str] = Counter()
    for run in history:
        unmatched.update(run.get("unmatched_expertise", ()))
        for row in run.get("usage", ()):
            totals = table.setdefault(row["agent_id"], {
                "runs": 0, "completed": 0, "added": 0,
                **{name: 0 for name, _ in COUNTED}})
            totals["runs"] += 1
            totals["completed"] += row["state"] == "COMPLETED"
            totals["added"] += bool(row["added_mid_run"])
            for name, field in COUNTED:
                totals[name] += row[field] > 0
    return table, unmatched


def render_routing(table: dict[str, dict[str, int]], unmatched: Counter[str]) -> str:
    if not table:
        return "no finished runs with usage records yet\n"
    lines = [f"{'agent':34} runs done added changed files findings criteria"]
    for agent_id, t in sorted(table.items(), key=lambda item: -item[1]["runs"]):
        lines.append(f"{agent_id:34} {t['runs']:4} {t['completed']:4} {t['added']:5} "
                     f"{t['with_changes']:13} {t['with_findings']:8} {t['with_criteria']:8}")
    if unmatched:
        lines.append("\nexpertise requested with no registered agent:")
        lines += [f"  {count}x {need}" for need, count in unmatched.most_common()]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ turns
def turn_table(history: Iterable[dict[str, Any]]
               ) -> dict[tuple[str, bool], dict[str, float]]:
    """Session turns per (complexity, editing), over finished runs that recorded them."""
    turns: dict[tuple[str, bool], list[int]] = {}
    hits: Counter[tuple[str, bool]] = Counter()
    for run in history:
        for sample in run.get("turns", ()):
            key = (str(run.get("complexity", "?")), bool(sample["edits"]))
            turns.setdefault(key, []).append(int(sample["turns"]))
            hits[key] += bool(sample["hit_limit"])
    return {key: {"sessions": len(values), "median": median(values), "max": max(values),
                  "at_limit": hits[key]}
            for key, values in turns.items()}


def render_turns(table: dict[tuple[str, bool], dict[str, float]]) -> str:
    if not table:
        return "no finished runs with turn records yet\n"
    limits = {level.value: turns for level, turns in MAX_TURNS_BY_COMPLEXITY.items()}
    lines = [f"{'complexity':10} {'session':9} {'limit':>5} {'sessions':>8} {'median':>6} "
             f"{'max':>4} {'at limit':>8}"]
    for (complexity, edits), t in sorted(table.items()):
        lines.append(f"{complexity:10} {'edit' if edits else 'read-only':9} "
                     f"{limits.get(complexity, '?'):>5} {t['sessions']:8} {t['median']:6g} "
                     f"{t['max']:4} {t['at_limit']:8}")
    return "\n".join(lines) + "\n"
