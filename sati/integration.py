"""Claude Code integration: drive Sati from a Claude Code session on your Claude plan.

``sati plan --json`` gives Claude Code a machine-readable activation plan: the
stages, and for each selected agent its system prompt, model, permissions and
which earlier phases' results it should receive. The global ``/sati`` command
(installed by ``sati install-command``) tells the Claude Code session to act as
the Master Orchestrator and launch only those agents. Unselected agents are
never loaded, so they cost no tokens.
"""

from __future__ import annotations

import sys
from pathlib import Path

from sati.allocation import PlanEstimate
from sati.analyzer import HeuristicAnalyzer
from sati.approval import AGENT_SENSITIVITY, assess_risk
from sati.context import RELEVANT_PHASES
from sati.intent import READ_ONLY_INTENTS, Intent
from sati.models import ActivationPlan, AgentSpec, Phase
from sati.policy import is_essential
from sati.prompts import PERMISSIONS, READ_ONLY_PERMISSION, agent_system_prompt
from sati.registry import AgentRegistry
from sati.routing import ModelRouter

MODEL_ALIAS_BY_RANK = {1: "haiku", 2: "sonnet", 3: "opus"}
DEFAULT_COMMAND_PATH = Path.home() / ".claude" / "commands" / "sati.md"
DEFAULT_AGENTS_DIR = Path.home() / ".claude" / "agents"

# Audit finding: in /sati mode "do not start other agents" was only an instruction.
# These two definitions have no agent-launch tool and no shell, so specialists
# cannot start agents or bypass the Master. Read-only phases cannot edit either.
READ_ONLY_PHASES = frozenset({Phase.DISCOVERY, Phase.DESIGN})
SPECIALIST_AGENTS = {
    "sati-specialist-readonly": ("Read, Grep, Glob",
                                 "a read-only Sati specialist (discovery and design work)"),
    "sati-specialist": ("Read, Grep, Glob, Edit, Write",
                        "a Sati specialist that may edit project files (build, verify, release)"),
}
SPECIALIST_TEMPLATE = """---
name: {name}
description: {description}. Used only by the /sati Master Orchestrator; follows the specialist system prompt given in the task.
tools: {tools}
---

You are {description}, working for the Sati Master Orchestrator.

- Follow the specialist system prompt and permissions given in your task exactly.
- You cannot start, stop or direct other agents, and you cannot run shell commands.
  If other expertise is needed, say so under ADDITIONAL EXPERTISE NEEDED.
- Report only what the task asks for, in the requested format.
"""


def subagent_type(spec: AgentSpec) -> str:
    return ("sati-specialist-readonly" if spec.phase in READ_ONLY_PHASES
            else "sati-specialist")


def agent_payload(spec: AgentSpec, router: ModelRouter, complexity, stage: int | None = None,
                  reason: str = "", read_only: bool = False) -> dict:
    route = router.route(spec, complexity)
    return {
        "agent_id": spec.agent_id,
        "name": spec.name,
        "phase": spec.phase.name,
        "stage": stage,
        "reason": reason,
        "model": route.profile.model,
        "model_alias": MODEL_ALIAS_BY_RANK[route.profile.rank],
        "subagent_type": subagent_type(spec),
        "essential": is_essential(spec),
        "sensitive_actions": [a.value for a in AGENT_SENSITIVITY.get(spec.agent_id, ())],
        "permissions": READ_ONLY_PERMISSION if read_only else PERMISSIONS[spec.phase],
        "context_from_phases": sorted(p.name for p in RELEVANT_PHASES[spec.phase]),
        "system_prompt": agent_system_prompt(spec),
    }


def plan_payload(registry: AgentRegistry, plan: ActivationPlan, estimate: PlanEstimate,
                 router: ModelRouter, *, candidates: tuple[dict, ...] = (),
                 facts: dict[str, str] | None = None) -> dict:
    a = plan.analysis
    read_only = a.intent in READ_ONLY_INTENTS
    reasons = {s.agent_id: s.reason for s in a.selections}
    stages = []
    for number, stage in enumerate(plan.stages, start=1):
        stages.append({
            "stage": number, "phase": stage.phase.name, "parallel": len(stage.agent_ids) > 1,
            "agents": [agent_payload(registry.get(i), router, a.complexity, number, reasons[i],
                                     read_only=read_only)
                       for i in stage.agent_ids],
        })
    payload = {
        "objective": a.objective, "complexity": a.complexity.value,
        "intent": a.intent.value, "risk": assess_risk(plan).value,
        # A question the Master can answer by reading code itself, with no agents.
        "direct_answer": a.intent == Intent.QUESTION,
        "technologies": list(a.technologies), "analyzer": a.analyzer, "notes": list(a.notes),
        "activated": len(plan.agent_ids), "registered": len(registry),
        "agent_ids": list(plan.agent_ids),
        "estimate": {"tokens": estimate.tokens, "list_price_usd": round(estimate.cost_usd, 4)},
        "stages": stages,
        "project_facts": dict(facts or {}),
    }
    if candidates:
        payload["candidates"] = list(candidates)
    return payload


def resolve_agent(registry: AgentRegistry, key: str, router: ModelRouter, complexity) -> dict | None:
    """Exact agent id, or the single best match for a free-text expertise request."""
    agent_id = HeuristicAnalyzer(registry).match_expertise(key)
    if agent_id is None:
        return None
    return agent_payload(registry.get(agent_id), router, complexity, reason=f"requested: {key}")


COMMAND_TEMPLATE = """---
description: Run Sati - one Master Orchestrator that activates only the specialist agents this task needs (uses your Claude plan, no API key)
argument-hint: <what you want built or changed>
---

You are the **Sati Master Orchestrator** for this request: $ARGUMENTS

**Precedence.** While you run this command, these steps override any global rule,
CLAUDE.md, skill or plugin that asks you to launch agents, swarms, planners or
reviewers. Specialist agents are started only by the Sati engine in step 6, which
gives them isolated workspaces, conflict checks, approval gates and checkpoints.
Do not edit project files yourself while the engine runs.

`SATI` below means `"{python}" -m sati`. Run every command from the project root.

1. **Plan.** Run `SATI plan --json --candidates 12 --state-dir .sati "$ARGUMENTS"`
   and read `intent`, `risk`, `direct_answer`, `stages`, `candidates` and
   `project_facts`. If it fails, show the error and stop.

2. **Answer directly when you can.** If `direct_answer` is true (the user asked a
   question), answer it yourself by reading the relevant code. Start no agents.

3. **Check the selection.** Compare the planned agents with the request and the
   candidates. Only if an agent is clearly missing or clearly irrelevant, rebuild
   the plan: `SATI plan --json --state-dir .sati --agents "<id,id,...>" [--intent
   change|investigate|question] "$ARGUMENTS"`, giving a one-line reason per change.
   Companion agents (tests, review, security) are re-added automatically.

4. **Ask only when the risk calls for it.** For `risk` "low" or "medium", state
   the plan in one short message and continue without waiting. For "high" or
   "irreversible", or when the user asked to review first, show the stages, the
   agents and their `sensitive_actions`, and ask. If the user approves those
   actions, pass each one as `--approve <action>` in step 6. Tell the user that an
   approval covers that action for every agent in this run.

5. **Test command** (intent "change" only): use `project_facts["test command"]`
   if present; otherwise find it in pyproject.toml, package.json, Makefile or the
   README. If there is none, run without `--test-command` and say so.

6. **Run the engine** in the background (it can take many minutes) and wait for
   it to finish:
   `SATI run "$ARGUMENTS" --agents "<final ids>" [--intent ...] --executor
   claude-code --allow-edits --pending-approvals --state-dir .sati --summary-json
   .sati/last-run.json [--test-command "<cmd>"] [--approve <action> ...]`

7. **Act on `.sati/last-run.json`** (`status`, `run_id`, `pending_approvals`):
   - `NEEDS_APPROVAL`: show each pending agent and action and ask the user. Then
     `SATI resume <run_id> --executor claude-code --allow-edits --pending-approvals
     --state-dir .sati --summary-json .sati/last-run.json [--test-command "<cmd>"]`
     with `--approve <action>` for each approved action (none if all declined).
   - `PAUSED` (Claude usage limit): tell the user; resume the same way later.
   - `INCOMPLETE`: report the escalations, unmet criteria and `open_findings`
     (critical or high defects in changed files that no fix round resolved). It is
     not a success.

8. **Report.** Each agent's outcome, every file changed, the test results, the
   acceptance criteria (met or unmet), open findings, escalations and open approvals. Report
   success only when `status` is `SUCCESS`.
"""


def command_text(python: str | None = None) -> str:
    return COMMAND_TEMPLATE.replace("{python}", python or sys.executable)


def specialist_text(name: str) -> str:
    tools, description = SPECIALIST_AGENTS[name]
    return SPECIALIST_TEMPLATE.format(name=name, tools=tools, description=description)


def install_command(dest: Path = DEFAULT_COMMAND_PATH, *, force: bool = False,
                    agents_dir: Path | None = None) -> list[Path]:
    """Install the /sati command and the two restricted specialist definitions."""
    agents_dir = agents_dir or (DEFAULT_AGENTS_DIR if dest == DEFAULT_COMMAND_PATH
                                else dest.parent.parent / "agents")
    targets = {dest: command_text()}
    targets.update({agents_dir / f"{name}.md": specialist_text(name)
                    for name in SPECIALIST_AGENTS})
    existing = [p for p in targets if p.exists()]
    if existing and not force:
        raise FileExistsError(f"{existing[0]} already exists; pass --force to replace it")
    for path, text in targets.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return list(targets)
