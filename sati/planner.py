"""Turn a TaskAnalysis into staged, dependency-ordered execution."""

from __future__ import annotations

from collections import defaultdict

from sati.models import ActivationPlan, Phase, Stage, TaskAnalysis
from sati.policy import criteria_verifier
from sati.registry import AgentRegistry
from sati.standards import writes_tests


def build_plan(
    registry: AgentRegistry, analysis: TaskAnalysis, max_parallel: int
) -> ActivationPlan:
    """Group agents by phase; a phase larger than ``max_parallel`` is split.

    A stage starts only after every earlier stage has finished, so DESIGN
    work always sees DISCOVERY output, BUILD sees DESIGN output, and so on.
    Within a phase, test writers run before the other agents, and the criteria
    verifier runs last.
    """
    if max_parallel < 1:
        raise ValueError("max_parallel must be at least 1")
    verifier = criteria_verifier(analysis.selected_ids)
    by_phase: dict[Phase, list[str]] = defaultdict(list)
    for agent_id in analysis.selected_ids:
        by_phase[registry.get(agent_id).phase].append(agent_id)

    stages: list[Stage] = []
    for phase in sorted(by_phase):
        ids = [a for a in by_phase[phase] if a != verifier]
        # Test writers go first, so reviewers (security and others) judge the change
        # together with its tests instead of before they exist.
        writers = [a for a in ids if writes_tests(registry.get(a))]
        reviewers = [a for a in ids if a not in writers]
        for group in (writers, reviewers):
            for start in range(0, len(group), max_parallel):
                stages.append(Stage(phase=phase,
                                    agent_ids=tuple(group[start:start + max_parallel])))
        if verifier in by_phase[phase]:
            # Last in its phase: it judges the tests and fixes the others write.
            stages.append(Stage(phase=phase, agent_ids=(verifier,)))

    return ActivationPlan(
        analysis=analysis,
        stages=tuple(stages),
        not_required_count=len(registry) - len(analysis.selected_ids),
    )


def format_plan(registry: AgentRegistry, plan: ActivationPlan) -> str:
    a = plan.analysis
    lines = [
        f"Objective:     {a.objective}",
        f"Complexity:    {a.complexity.value}",
        f"Technologies:  {', '.join(a.technologies) or '-'}",
        f"Analyzer:      {a.analyzer}",
        f"Activated:     {len(plan.agent_ids)} of {len(registry)} agents "
        f"({plan.not_required_count} stay INACTIVE)",
    ]
    lines += [f"Note:          {n}" for n in a.notes]
    reasons = {s.agent_id: s.reason for s in a.selections}
    for number, stage in enumerate(plan.stages, start=1):
        mode = "parallel" if len(stage.agent_ids) > 1 else "single"
        lines.append(f"\nStage {number} - {stage.phase.name} ({mode})")
        for agent_id in stage.agent_ids:
            spec = registry.get(agent_id)
            lines.append(f"  - {spec.name} [{spec.tier.value}]: {reasons[agent_id]}")
    return "\n".join(lines)
