# Token optimisation and resource management

This document describes the platform-level services that keep token use, API
cost and execution time down without dropping required engineering checks.
The agents (the original 156 plus 46 added roles), their system prompts, the analyzer, the lifecycle and the
approval rules are unchanged. The services plug into the existing single
`MasterOrchestrator`.

## Architecture

```
                         MasterOrchestrator  (only component that changes agent state)
                                 │
     analyse ─► select ─► plan ─► estimate ─► per agent: ┌────────────────────────────┐
                                                         │ ResourceAllocator (advises)│
                                                         │  1 ModelRouter.route       │
                                                         │  2 ContextManager.build    │
                                                         │  3 ResultCache.get         │
                                                         │  4 call / spend limits     │
                                                         │  5 TokenBudgetManager.grant│
                                                         └────────────────────────────┘
                                 │  Master decides: run, reuse, stop, or ask a human
                                 ▼
                       ExecutionController.run  (bounded parallelism, call limit)
                                 ▼
          settle: book actual tokens and cost ─► validate ─► approve ─► cache ─► remember
                                 ▼
                    UsageMonitor + audit log ─► dashboard / JSON
```

`PlatformServices` (`sati/services.py`) bundles the services. `ResourceManager`
keeps its original API and now owns the budget manager and the router.

## Services

| Service | Module | What it does |
|---|---|---|
| Token Budget Manager | `budget.py` | Estimates each call, grants tokens and sets the call's `max_tokens` from the grant. Protects a reserve (default 20%) that only essential agents can use. Enforces an optional USD spend limit. |
| Context Manager | `context.py` | Sends each agent only relevant finished work: digests from the phases it depends on, plus its own domain. Excerpts of up to 3 matching project files go to coding and verification agents only. Persistent decision records are kept separate from task context. |
| Cost-Aware Model Router | `routing.py` | Starts from the agent's tier and adapts: simple optional work drops one model rank, and a retry climbs one rank. Picks only models the provider confirmed are available. |
| Smart Caching | `cache.py` | Reuses accepted results when every input is unchanged. Also caches paid task analyses. |
| Communication Optimiser | `communication.py` | Agents never message each other. Summaries become digests of at most 600 characters, cut at a sentence end, and identical findings are merged. |
| Execution Controller | `execution.py` | Concurrency cap, optional per-run model-call limit, bounded exponential backoff, per-agent timing, peak concurrency. |
| Monitoring | `monitoring.py` | Tokens (input, output, cache read/write), cost per agent and per provider/model, failures, retries, cache hits, savings, and a timestamped audit log. |
| Dashboard | `dashboard.py` | `--dashboard` prints a terminal view. `--metrics-out` writes everything, including the audit log, as JSON. |

**Essential agents** (`policy.py`): the quality and security domains,
`code-review-agent` and `requirements-analyst`. They are never routed to a weaker
model, can draw on the reserve, and are never skipped silently.

## Rules the services enforce

* **Budget limits.** Before a call, an agent must get a grant. Optional agents
  stop first when budget runs short ("token budget kept for essential checks").
  An essential agent that does not fit triggers a `budget_overrun` approval. If
  the human denies it, the agent stops and the report lists an
  **ESCALATION: essential check not run**. If the upfront estimate exceeds the
  budget, the CLI asks before starting (exit code 3 if denied).
* **Spend limit.** `--spend-limit` (USD). The check counts money already spent
  plus the estimated cost of calls still in flight. Each approval raises the
  limit only enough for that one call, so total spend never exceeds the limit
  plus the amounts a human approved.
* **Call limit.** `--max-model-calls` is counted per parallel batch. Agents past
  the limit stop, and essential ones are escalated, so the run never crashes.
  If execution itself fails, every grant is released and the agents are marked
  failed.
* **No stale cache.** The key hashes the exact system and user prompts, which
  include the request, upstream digests, decision records and file excerpts.
  It also covers the agent id and tier (which set effort and output budget),
  the prompt version, the executor, the provider, the model, and each excerpted
  file's mtime and size. Any change gives a new key. Entries also expire after
  7 days. Only `COMPLETED` results are stored. Cached results still go through
  output validation and human approval. When an architecture decision is
  recorded, later runs see it, so they recompute on purpose. An identical
  request is served fully from cache once the recorded decisions stop changing.
* **Stop and retry.** Agents are single-shot. A failed task gets at most
  `max_attempts` tries, with backoff and a stronger model on each retry. An
  identical error twice in a row stops the agent and escalates. No retry starts
  once the budget is exhausted.
* **Central control.** The allocator and the services only advise. All state
  changes, approvals and stops happen in `MasterOrchestrator`. Specialists can
  only *request* expertise.

## Provider-specific behaviour (Claude)

* Token usage comes from `response.usage`, including `cache_read_input_tokens`
  and `cache_creation_input_tokens`. These are billed at cache rates.
* The analyzer's 202-agent catalog is the same on every call, so it is sent as a
  `cache_control` system block (prompt caching).
* `--exact-token-count` estimates with `messages.count_tokens` and falls back
  to the heuristic estimate (with a logged warning) if that call fails.
* Before a real run, `models.retrieve` checks each configured model. The router
  uses only the models found.
* Prices live in `routing.DEFAULT_PROFILES`. To add another provider, add
  profiles and an `Executor` that handles that `task.provider`.

## Claude plan backend (`--executor claude-code`)

* **Sign-in, not a key.** Each agent runs as `claude -p` with the Claude Code
  sign-in. `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are removed from the
  child environment. `--bare` is never used, because it accepts only API keys.
* **Lean sessions.** These flags are always passed: `--setting-sources project`,
  `--strict-mcp-config`, `--exclude-dynamic-system-prompt-sections`,
  `--disable-slash-commands` and `--no-session-persistence`, plus an explicit
  `--system-prompt-file`. They skip user plugins, MCP tools and settings. A
  trivial call measured about 9.4K input tokens instead of about 136K on the
  default session (−93%). A real agent call measured about 4.3K.
* **Usage.** Token counts come from the session's JSON `usage`. The dollar
  figures on the dashboard are list-price equivalents, useful for comparison;
  on a plan, usage counts against your plan limits instead of being billed.
* **Known gaps.** The CLI has no per-call output-token cap, so budgets are
  enforced through grants and actual accounting rather than a hard
  `max_tokens`. Exact token counting (`--exact-token-count`) needs the API and
  is refused with this backend. Model availability is not pre-checked; an
  unavailable model fails that call, and the retry moves to a stronger model.

## Configuration (CLI)

| Option | Default | Purpose |
|---|---|---|
| `--token-budget` | 2,000,000 | total tokens per run |
| `--reserve-ratio` | 0.2 | budget share protected for essential checks |
| `--spend-limit` | none | USD ceiling; exceeding it needs approval |
| `--max-model-calls` | none | cap on model calls per run |
| `--max-concurrency` | 4 | parallel agents |
| `--state-dir DIR` | none | persist `cache.json` and `knowledge.json` (decision records) |
| `--no-cache` | off | disable result and analysis caching |
| `--project-root DIR` | none | enable on-demand file excerpts |
| `--exact-token-count` | off | use the provider's token counter |
| `--dashboard`, `--metrics-out FILE` | off | monitoring output |

## Measured effect

`python -m sati.benchmark` is a simulated benchmark: no API calls, and it runs
the same each time. Each agent is billed the input tokens of the exact prompt
the platform would send, plus a fixed output size per tier, and returns a
typical 1,200-character summary. "Before" reproduces the original behaviour:
every finished summary forwarded at up to 1,500 characters (last 12), a fixed
tier-to-model mapping, no cache.

| Scenario | Input tokens before → after | All tokens | Cost |
|---|---|---|---|
| Google auth, React + FastAPI | 12,883 → 5,810 (−54.9%) | −11.6% | −2.4% |
| New booking web app | 27,637 → 10,472 (−62.1%) | −20.2% | −3.8% |
| Slow SQL query fix | 2,612 → 1,658 (−36.5%) | −4.2% | −0.7% |
| Changelog and release notes | 585 → 585 (0%) | 0% | −93.2% (routed to Haiku) |
| **Total** | **43,717 → 18,525 (−57.6%)** | **−14.4%** | **−4.8%** |

An identical repeat request costs **0 tokens** because it is served from cache.
Each scenario completes the same agents before and after, so no checks were
dropped.

Output is held constant in the simulation, so the output-side effects are not
measured. Those are the conciseness rule in the agent prompt and the per-agent
`max_tokens` caps. Output tokens dominate cost, so measuring them needs real
runs.

## Limitations

* The savings above are simulated. Real token and quality comparisons need API
  runs. Use `--dashboard` and `--metrics-out` to record them.
* Answer quality is not measured automatically. The benchmark only checks that
  the same agents complete.
* File retrieval uses keyword matching (up to 5,000 files, 200 KB each), not
  semantic search.
* There is no research or dependency-information cache, because the platform
  has no such tools yet. `ResultCache` is generic and can store them when added.
* Haiku pricing above 100K-token prompts is not modelled.
* Prompt caching applies to the analyzer only. Specialist system prompts are
  shorter than the minimum cacheable prefix.
