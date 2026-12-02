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

Only you decide which agents run. Specialists never start other agents.

1. **Plan.** Run this command and parse its JSON output:
   `"{python}" -m sati plan --json "$ARGUMENTS"`
   If it fails, show the error and stop.

2. **Confirm.** Show the user the stages and each agent's name and model. Mention
   any agent with `sensitive_actions`. Ask for approval before starting, unless the
   user already told you to proceed. Never activate agents outside the plan.

3. **Execute stage by stage**, in order. Start each stage only after the previous
   one is finished. Launch the agents of one stage **in parallel**, in a single
   message. For each agent, use the Agent tool with `subagent_type: <subagent_type>`
   from the plan (`sati-specialist` or `sati-specialist-readonly`; never
   `general-purpose`), `model: <model_alias>` and this prompt:
   - the agent's `system_prompt`, word for word;
   - `Permissions: <permissions>`;
   - the user request and the plan's objective;
   - "Completed work:" with a digest of at most 600 characters per finished agent,
     but only from agents whose phase is in that agent's `context_from_phases`;
   - "Do not start other agents. Work only within your remit. Finish with:
     SUMMARY (max 80 words), CHANGES (files touched), SENSITIVE ACTIONS (needing
     human approval), ADDITIONAL EXPERTISE NEEDED, STATUS (completed or blocked)."

4. **Review each result.**
   - Reject empty or blocked results. Retry an agent at most once, with
     `model: opus`.
   - Before carrying out anything listed under SENSITIVE ACTIONS, ask the user
     (production deployment, deleting files, destructive database changes,
     architecture changes, external communication, payments, security decisions).
   - If more expertise is needed, run `"{python}" -m sati agent --json "<need>"`.
     If it returns an agent, run it next under the same rules. Add at most 8
     extra agents in total.

5. **Run the tests yourself.** Specialists have no shell. After the last BUILD or
   VERIFY stage, if files changed, run the project's test command (ask the user if
   you cannot find it). If tests fail, run `"{python}" -m sati agent --json
   build-error-resolver` and launch it with the failure output; then run the tests
   again. If they still fail, report it as an escalation. Never report success
   with failing tests.

6. **Never skip essential checks** (`"essential": true`: testing, security, code
   review, requirements) to save time or tokens. If one cannot run, say so clearly.

7. **Report.** Summarise each agent's outcome, list every file changed, the test
   results, and any open escalations or unresolved issues.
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
