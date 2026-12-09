# Sati: Master Orchestrator Agent

One central **Master Orchestrator** manages a pool of **205 registered specialised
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

python -m sati agents                       # list the 205 registered agents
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
1. It runs `sati plan --json --candidates 12`, which returns the request's intent, risk level, plan and a shortlist of candidate agents.
2. If you asked a question, it answers you directly and starts no agents.
3. It checks the selection and can replace agents with `--agents`. Companion checks such as tests, review and API security are always re-added.
4. It asks you first only when the risk is `high` (for example deletion or architecture changes) or `irreversible` (deploys, destructive database work, payments, outbound messages). Low- and medium-risk work starts straight away.
5. It runs the plan with the Sati engine (`sati run --executor claude-code --allow-edits --pending-approvals`). The engine adds workspace isolation, conflict checks, approval gates, budgets, Master-run tests and checkpoints.
6. If the engine needs an approval, the run stops with status `NEEDS_APPROVAL`. The Master asks you, then continues with `sati resume <run_id> --approve <action>`.

The other 190+ agents are never loaded, so they cost nothing.

**Intent and risk.**

| Intent | Example | Agents may edit? |
|---|---|---|
| `question` | "Explain how retries work" | No |
| `investigate` | "Why is the login page slow?", "Review X, do not change code" | No |
| `change` | "Add pagination to api.py" | Yes, in isolated copies |

- A plan is never empty. A change with no matching specialist gets `feature-implementer`, or `technical-writer` for documentation files. A diagnosis gets `root-cause-analyst`.
- Irreversible actions always need a human, even with `--mode auto`.

**Interruptions, approvals and history.**
- Every claude-code run writes a checkpoint to `.sati/runs/<run_id>/` (the folder ignores itself in git).
- `sati resume <run_id>` continues a run after a crash, a closed terminal or a Claude usage limit. Finished agents are not re-run.
- A usage limit pauses the run (status `PAUSED`) instead of failing it.
- `sati history` lists recent runs. `sati lessons` lists remediation lessons.
- Exit codes: `0` success, `1` incomplete, `2` bad request, `3` budget refused, `4` needs approval, `5` paused.

**Verification.**
- The requirements analyst writes acceptance criteria. Without one, the request itself is the criterion.
- `code-review-agent` checks each criterion. Unmet criteria trigger one fix-and-re-check round before the run is marked `INCOMPLETE`.
- If an agent claims it added tests but changed no test file, the run is escalated.
- A test command that passed is remembered as a project fact and reused.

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

**In `/sati` mode**, specialists run inside the engine as lean `claude -p` sessions, the same as `sati run`. `sati install-command` still installs the restricted `sati-specialist-readonly` and `sati-specialist` agent definitions for manual use. Neither has a shell or an agent-launch tool.

`--executor claude` / `--analyzer claude` are the alternative: they call the
Claude API directly and need `ANTHROPIC_API_KEY`. If any Claude analyzer
fails, the Master falls back to the offline heuristic analyzer and records
this in the plan notes.

## Dissertation to journal paper

Academic requests get an *academic plan*: academic agents only, plus field
specialists (statistics, ML ...) who read but never edit. No code companions run.
Design and rationale: `audit/round-3/ACADEMIC_PUBLICATION_AUDIT.md`.

| Agent | Stage | Does |
|---|---|---|
| `academic-researcher` | DISCOVERY | assesses the research, literature and gap; shortlists journals; turns author guidelines into a checklist; checks citations and references (web search and fetch) |
| `manuscript-editor` | BUILD | the only writer: converts and edits into `manuscript/`, logs every change in `manuscript/CHANGELOG.md` |
| `manuscript-reviewer` | VERIFY, last | independent peer review; checks fidelity, attribution and journal compliance |

A dedicated citation checker was benchmarked and cut: a generic assistant with the
same web tools beat it 3-0 at 0.57x the tokens (`audit/round-3/compare_academic_v2/`).

Put the dissertation in Markdown or LaTeX, one file per chapter (convert a `.docx`
once, e.g. `pandoc thesis.docx -o thesis/thesis.md`). Then work in two runs:

```bash
# 1. Assess and shortlist journals (read-only)
sati run "Assess my dissertation and shortlist journals for it" --executor claude-code

# 2. Convert for the journal you chose; thesis/ can never be changed
sati run "Convert my MSc dissertation into a journal paper" --executor claude-code \
    --allow-edits --source thesis --target-journal "Journal Name"
```

Safeguards: a change to any `--source` file is refused; after the editor's work the
Master checks, with no model call, that the manuscript adds no number or citation the
dissertation does not contain (`provenance.py`), and sends findings back to the editor;
a change to a finding, method or conclusion (`research_content_change`) always needs
your approval, even in AUTO mode. Sati never guarantees acceptance and does not run a
plagiarism check: use your institution's similarity tool before submitting.

The provenance check is a safety net, not proof: a number counts as sourced if it
appears anywhere in the dissertation's body (reference lists do not count), so an
invented value that happens to appear elsewhere passes; derived values (a percentage
computed from counts) are flagged for you to confirm. `sati resume` keeps the run's
`--source` paths from its checkpoint.

Benchmark the academic agents against a generic academic assistant on a seeded
dissertation excerpt: `sati compare --academic --out audit/compare_academic`.

## Example plan

```
Activated:     9 of 205 agents (196 stay INACTIVE)
Stage 1 - DISCOVERY   Requirements Analyst
Stage 2 - DESIGN      Software Architect
Stage 3 - BUILD       Frontend Developer, Backend Developer, Authentication Authorisation Agent
Stage 4 - VERIFY      Api Security Agent, Unit Testing Agent, Integration Testing Agent, Code Review Agent
```

## Design rules and where they are enforced

| Rule | Where |
|---|---|
| Exactly one Master Agent; only it changes agent state | `orchestrator.py` (`_set` is the only caller of `lifecycle.transition`) |
| 205 registered agents (the original 156 plus 49 added roles), read-only, default `INACTIVE` | `catalog.py`, `registry.py` (count checked at load) |
| Lifecycle `INACTIVE → SELECTED → QUEUED → ACTIVE → REVIEW → COMPLETED`, plus `FAILED` and `STOPPED` | `lifecycle.py` (illegal transitions raise) |
| Only necessary agents | `analyzer.py`: keyword scoring, one agent per overlapping framework domain, companion rules |
| Stages and parallelism | `planner.py`: phases run in order; agents in a phase run in parallel, up to `--max-concurrency` |
| Continuous reassessment | `orchestrator._reassess`: requested expertise is mapped to registered agents, capped by `max_added_agents` |
| Cost control | `resources.py` + optimisation services: per-agent token grants with a reserve for essential checks, spend limit, cost-aware model routing, result caching, relevance-filtered context. See [docs/OPTIMISATION.md](docs/OPTIMISATION.md) |
| Human approval (default REVIEW mode) | `approval.py`: agent-level gates (deploy, migrations, deletion…) and result-level `sensitive_actions`. Irreversible actions are asked even in AUTO mode. |
| Intent-shaped plans | `intent.py` + `analyzer.apply_selection_policy`: questions and investigations run read-only, and no plan is empty |
| No silent failures | `failures.py`: transient errors retry on the same model, schema or blocked errors retry one tier up, environment errors escalate, and usage limits pause the run. A failing specialist hands over to its domain generalist once. |
| Resumable runs | `session.py` + `journal.py`: a checkpoint after every agent, plus `sati resume` |
| Acceptance check | `orchestrator._verify_criteria`: the verifier reports each criterion; unmet ones get a fix round |
| Learning under supervision | `lessons.py`: built-in and human-approved lessons guide remediation; new candidates are proposed, never auto-applied |

Agents (executors) are stateless. They receive a prepared `AgentTask`, which
includes summaries of the upstream agents' output, and return an `ExecutionResult`.
They cannot activate other agents. They can only list `additional_expertise`,
and the Master decides whether to act on it.

## Extending

* **Add or adjust agents:** edit `sati/catalog.py`. The registry checks for
  exactly 205 agents, so change `EXPECTED_AGENT_COUNT` in `registry.py` if the
  pool size changes on purpose.
* **Another LLM backend:** implement the `Executor` protocol (`execute(task) -> ExecutionResult`).
* **Approvals from a UI or chat:** implement the `Approver` protocol.
