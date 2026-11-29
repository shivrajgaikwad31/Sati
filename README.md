# Sati: Master Orchestrator Agent

One central **Master Orchestrator** manages a pool of **202 registered specialised
agents**. For each request it activates **only** the agents that request needs.
Every other agent stays `INACTIVE`.

```
request ──► Master Orchestrator
              1. analyze   (objective, complexity, stack, required expertise)
              2. select    (only necessary agents + companion rules)
              3. plan      (phase-ordered stages; parallel inside a stage)
              4. gate      (human approval for sensitive work - REVIEW mode)
              5. execute   (bounded concurrency, token budget, per-tier model)
              6. validate  (REVIEW state; blocked/empty output → FAILED → retry)
              7. reassess  (agents may *request* expertise; the Master decides)
              8. report
```

## Quick start

```bash
pip install -e ".[dev]"

python -m sati agents                       # list the 202 registered agents
python -m sati plan "Add Google authentication to my existing React and FastAPI application."
python -m sati run  "Containerise the API with Docker and deploy to production"   # dry run
python -m sati run  "..." --executor claude --analyzer claude                     # real agents
python -m sati run  "..." --dashboard --metrics-out metrics.json --state-dir .sati
python -m sati.benchmark                    # simulated before/after token comparison
python -m pytest --cov=sati
```

## Use it with your Claude plan (no API key)

Sati can use your existing Claude Code sign-in, so usage counts against your
Claude plan and no API key is involved. API-key environment variables are
removed before every agent session, so a stray key can never bill the API.

**Inside Claude Code (recommended for building software).** After installing
(`pip install --user -e .`, then `python -m sati install-command`), run this in
any project:

```
/sati Add Google authentication to my React and FastAPI app
```

The Claude Code session becomes the Master Orchestrator:
1. It runs `sati plan --json`.
2. It shows you the plan and asks before starting.
3. It runs only the selected agents, stage by stage, with agents in a stage in parallel.
4. It asks before any sensitive action.

The other 190+ agents are never loaded, so they cost nothing.

**From the terminal, with Sati's budgets, cache and dashboard:**

```bash
sati run "..." --executor claude-code                     # agents can read the project
sati run "..." --executor claude-code --allow-edits       # build/verify/release agents may edit files
sati run "..." --executor claude-code --allow-edits --test-command "python -m pytest -q"
sati run "..." --executor claude-code --analyzer claude-code --dashboard
```

Each agent is a lean `claude -p` session: no user plugins, MCP servers or
settings. A trivial call measured about 9K input tokens this way, against
about 136K for a default session. Agents never get shell access.

**How edits reach your project (`--allow-edits`).**
- Each edit-capable agent works in a temporary copy of the project. Your files are not touched during the agent session.
- The Master validates the result and asks for approval (REVIEW mode). Only then does it apply the changes.
- Applying is all-or-nothing. If any write fails, the project is restored.
- A file that changed in the project in the meantime is a conflict. The agent retries on fresh files.
- Deletions need `file_deletion` approval.
- Changes to files that control execution need `execution_config_change` approval: `conftest.py`, `pyproject.toml`, `package.json`, CI folders and similar.

**Master-run tests (`--test-command`).** Specialists cannot run commands. After the last build/verify stage, the Master runs your test command itself.
- If tests fail, it activates `build-error-resolver` with the failure output, then re-runs the tests.
- If tests still fail, the run reports an escalation. It never reports success with failing tests.

**In `/sati` mode**, specialists run as restricted agents: `sati-specialist-readonly` (Read/Grep/Glob) for discovery and design, `sati-specialist` (+Edit/Write) for build, verify and release work. Neither has a shell or an agent-launch tool. Both are installed by `sati install-command`.

`--executor claude` / `--analyzer claude` are the alternative: they call the
Claude API directly and need `ANTHROPIC_API_KEY`. If any Claude analyzer
fails, the Master falls back to the offline heuristic analyzer and records
this in the plan notes.

## Example plan

```
Activated:     9 of 202 agents (193 stay INACTIVE)
Stage 1 - DISCOVERY   Requirements Analyst
Stage 2 - DESIGN      Software Architect
Stage 3 - BUILD       Frontend Developer, Backend Developer, Authentication Authorisation Agent
Stage 4 - VERIFY      Api Security Agent, Unit Testing Agent, Integration Testing Agent, Code Review Agent
```

## Design rules and where they are enforced

| Rule | Where |
|---|---|
| Exactly one Master Agent; only it changes agent state | `orchestrator.py` (`_set` is the only caller of `lifecycle.transition`) |
| 202 registered agents (the original 156 plus 46 added roles), read-only, default `INACTIVE` | `catalog.py`, `registry.py` (count checked at load) |
| Lifecycle `INACTIVE → SELECTED → QUEUED → ACTIVE → REVIEW → COMPLETED`, plus `FAILED` and `STOPPED` | `lifecycle.py` (illegal transitions raise) |
| Only necessary agents | `analyzer.py`: keyword scoring, one agent per overlapping framework domain, companion rules |
| Stages and parallelism | `planner.py`: phases run in order; agents in a phase run in parallel, up to `--max-concurrency` |
| Continuous reassessment | `orchestrator._reassess`: requested expertise is mapped to registered agents, capped by `max_added_agents` |
| Cost control | `resources.py` + optimisation services: per-agent token grants with a reserve for essential checks, spend limit, cost-aware model routing, result caching, relevance-filtered context. See [docs/OPTIMISATION.md](docs/OPTIMISATION.md) |
| Human approval (default REVIEW mode) | `approval.py`: agent-level gates (deploy, migrations, deletion…) and result-level `sensitive_actions` |
| No silent failures | Executor errors become `FAILED` with the error recorded, one retry, then `STOPPED` |

Agents (executors) are stateless. They receive a prepared `AgentTask`, which
includes summaries of the upstream agents' output, and return an `ExecutionResult`.
They cannot activate other agents. They can only list `additional_expertise`,
and the Master decides whether to act on it.

## Extending

* **Add or adjust agents:** edit `sati/catalog.py`. The registry checks for
  exactly 202 agents, so change `EXPECTED_AGENT_COUNT` in `registry.py` if the
  pool size changes on purpose.
* **Another LLM backend:** implement the `Executor` protocol (`execute(task) -> ExecutionResult`).
* **Approvals from a UI or chat:** implement the `Approver` protocol.
