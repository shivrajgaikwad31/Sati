# Sati: architecture review, intelligence and autonomy roadmap (round 3)

Date: 2026-11-30. Scope: everything in this repository plus the installed Claude Code integration
(`~/.claude/commands/sati.md`, `~/.claude/agents/sati-specialist*.md`). Nothing was modified.

**Evidence used**

- Source code: all 33 modules in `sati/` (4,793 lines).
- Test run in this session: **186 passed, 1 skipped, 94% coverage**.
- Round-2 live audit: `audit/round-2/AUDIT_REPORT.md`, with the workflow logs and metrics.
- Routing probes run in this session with `python -m sati plan "<request>"`.

**Limits of this review**

- I did not run `/sati` live. No recorded live run of `/sati` exists anywhere in the repo.
- I made no new live agent calls in this session.
- I could not verify whether the subagents launched by `/sati` load the user's global `CLAUDE.md` and rules.
- Token costs are list-price equivalents taken from the round-2 metrics. On the Claude plan they are not charged as money.

---

## 0. Implementation status (updated 2026-12-01)

Every roadmap item in §13 was implemented on 2026-12-01. The analysis below is kept as written on 2026-11-30, so it describes the system *before* these changes.

| Item | Where | Verified by |
|---|---|---|
| P1.1 `/sati` made safe | `integration.COMMAND_TEMPLATE`: `/sati` drives the engine (superseded by P3.1); precedence over global agent rules; empty plan → direct answer | `test_claude_code.py::test_install_command` |
| P1.2 Irreversible always asks | `approval.IRREVERSIBLE_ACTIONS`, `ApprovalGate(always_ask=…)`; only the sandboxed audit and benchmark waive it | `test_core.py` (×4), `test_orchestrator.py` |
| P1.3 Intent + never-empty plans | `intent.py`, `analyzer._fallbacks`, read-only sessions | `test_routing_golden.py` |
| P1.4 Golden routing suite | `tests/test_routing_golden.py` (16 requests + intent rules + risk) | CI |
| P2.1 Master-led selection | `plan --candidates N`, `--agents`, `--intent`; companion rules still applied | `test_routing_golden.py` |
| P2.2 Risk-based autonomy | `approval.assess_risk` in the plan payload; `/sati` asks only for high or irreversible risk. A separate `--mode risk` was not added, because REVIEW mode already gates only sensitive actions. | `test_plan_risk` |
| P2.3 Acceptance criteria + claim check | `contract.EXECUTOR_SCHEMA` (`acceptance_criteria`, `criteria_results`), `orchestrator._verify_criteria/_remediate_criteria/_check_claims` | `test_round3.py` |
| P2.4 Journal, resume, history | `session.py`, `journal.py`, `sati resume/history`, `--summary-json`, exit codes 4 and 5 | `test_round3.py` |
| P2.5 Agent remits | `remits.py` (25 agents), `PROMPT_VERSION` 5 | `test_remits_belong_to_registered_agents` |
| P2.6 Handover + project facts | `handover` schema field used downstream; `knowledge.json` facts (verified test command) | `test_round3.py` |
| P3.1 Single engine for `/sati` | `/sati` runs `sati run … --pending-approvals` and resumes after approvals | template test + live run below |
| P3.2 Failure classes | `failures.py`; transient → same tier, limit → PAUSED, environment → escalate | `test_round3.py` |
| P3.3 Lessons store | `lessons.py`; the two round-2 hints migrated; candidates proposed, applied only when a human approves them | `test_round3.py`, `test_delivery.py` |
| P3.4 Generalist fallback | `orchestrator._fall_back` | `test_round3.py` |
| P3.5 Run deadline | `--max-run-minutes` | `test_round3.py` |
| P3.6 Overlap corrections | `analyzer.UNCAPPED_AGENTS`; 2 trigger fixes found by the golden suite | golden suite |
| §16 Code quality standard (2026-12-02) | `standards.py`: `CODE_QUALITY_STANDARD` in the system prompt of every agent in an edit phase (156 of 202; only 25 had a remit before), `PROMPT_VERSION` 6. `QUALITY_GATE_CRITERIA` (conventions, robustness, completeness) are checked by `code-review-agent` once a BUILD agent has completed; an unmet one goes through the existing fix-and-re-check round and keeps the run from SUCCESS. A verifier that skips criteria is now escalated. After a test-fix round the verifier re-checks whenever it has criteria (before, only when an analyst had written some), so code from a fix round also passes the gate. | `test_round3.py`; 280 passed, 1 skipped. Live 2026-12-04 (`live/s16_quality*`, run `20261204-111138-0a89`): SUCCESS, `[CRITERIA] 7 checked: all met` (4 requirements + 3 gate, each with evidence), Master tests passed. The verifier renamed criteria in its report, which is why skipped criteria are detected by count, not text. |

Unit test results: **270 passed, 1 skipped** (was 186 passed). Coverage was 94% before the review fixes below.

Commits on branch `round-3-autonomy`, each passing its own test suite:

| Commit | Roadmap items | Tests at that commit |
|---|---|---|
| `6464e7a` | P1.2 irreversible and execution-config actions always ask | 192 passed |
| `6751358` | Engine: P1.3, P1.4, P2.1–P2.6, P3.2–P3.6 | 270 passed |
| `3c65248` | P1.1 / P3.1 `/sati` drives the engine | 270 passed |

**Independent code review of the changes** (a separate reviewer agent) found 10 issues. All 10 are fixed, each with a regression test in `tests/test_round3.py`:

| Severity | Issue | Fix |
|---|---|---|
| HIGH | Agents stopped by the deadline, token budget or call limit could never be resumed | `RESUMABLE_STOPS` are re-run on resume |
| HIGH | The current CLI wording "You've hit your limit" was not treated as a usage limit, so the run retried into an exhausted plan | Added to `FailureClass.LIMIT` |
| MEDIUM | Authentication errors were retried and handed to the fallback agent | Now `ENVIRONMENT`: escalated at once |
| MEDIUM | An agent's own summary text could set the failure class (e.g. pause the run) | Master-generated prefixes are classified first |
| MEDIUM | A resumed agent inherited its old last error, so its first failure counted as "repeated" | Retry bookkeeping is reset on resume |
| MEDIUM | After a pause, other failed agents in the same batch were still retried | No retries once paused |
| MEDIUM | AUTO mode approved changes to `conftest.py`, `package.json` and CI files, which the Master then executes | `EXECUTION_CONFIG_CHANGE` is always asked |
| LOW | `--approve` covers every agent in the run | `/sati` now tells the user so |
| LOW | Resuming repeated escalations | Escalations are de-duplicated |
| LOW | Criteria could be stale after a test-fix round | The verifier re-checks after a test fix when criteria exist |

The live wf1 run above came before these fixes. None of them changes a path that run took.

**Live check, 2026-12-01**: wf1 run with the exact engine command `/sati` now uses (`sati run … --executor claude-code --allow-edits --pending-approvals --state-dir .sati --summary-json …`, fixture in `audit/round-3/live/`, log `wf1.log`, summary `wf1.summary.json`).

| Check | Result |
|---|---|
| Final status | **SUCCESS**, exit 0, run `20261201-070844-c70f` |
| Agents | Plan picked 4 (intent `change`, risk `medium`); all 4 completed on the first attempt; 4 calls, the same as the round-2 baseline |
| Acceptance criteria | `requirements-analyst` wrote 5; `code-review-agent` reported all 5 met |
| Tests | Master test run passed; the hidden acceptance test passes (it failed before the run) |
| Tokens | 119,065 in (including cache) / 6,027 out. Round 2 used 4,020 out; the increase pays for the criteria and the six focused tests. |

This confirms that the new contract fields (`handover`, `acceptance_criteria`, `criteria_results`) work with real `claude -p` sessions.

**Live approval scenario, 2026-12-02** (`live/approval_dead_code*/`, logs `approval*.step*.log`).

The request was "Remove the dead code from pricing.py". The plan's risk was `high`, because `dead-code-cleaner` needs `file_deletion` approval to activate. Every run used the `/sati` engine command with `--pending-approvals` and no pre-approval, then `sati resume <run_id> --approve file_deletion`.

The resume mechanics worked from the first run: the run stopped with exit 4 and status `NEEDS_APPROVAL`, the pending approval was recorded, resume used the same run ID, completed agents were not re-run, and `sati history` showed the run. But in three runs, **another agent did the held work before you could approve it**. Each bypass was fixed with a regression test, and the next run checked the fix:

| Run | What did the held work | Fix |
|---|---|---|
| v1 | `python-developer`, planned only because a `.py` file was named | A language specialist implied only by a file name is dropped when a build agent that needs approval is in the plan (`analyzer._raw`; golden case added) |
| v2 | `build-error-resolver`, started by the acceptance-criteria fix round | No automatic fix round, for criteria or tests, while agents wait for approval; it escalates instead. On resume the verifier re-checks once the held agent has run. Delivery is re-judged on resume, and a held run is not reported as "no change applied". |
| v3 | `python-developer`, added by reassessment at another agent's request | Agents added mid-run (reassessment or fallback) run read-only while any agent waits for approval |
| **v4** | **Nothing**: the dead code was still present at `NEEDS_APPROVAL` | Resume ran `dead-code-cleaner`, which removed the code, then `code-review-agent` re-checked the criteria (all met). Master tests passed, the run ended **SUCCESS** (exit 0), and the hidden acceptance test passes. |

**Remaining limit:** a planned implementer that you asked for in the same request can still do overlapping work. For example, "refactor X and remove dead code" plans `refactoring-agent` next to `dead-code-cleaner`. The approval gate applies to an agent's activation, not to a kind of edit. Actual file deletions are always gated when they are applied, whichever agent makes them.

**Not yet verified live:**
- the full `/sati` slash-command conversation, where Claude Code itself follows the template;
- a real usage-limit pause;
- wf2–wf5.

These are covered only by unit tests.

**One observation from the live run, now fixed:** the read-only `requirements-analyst` put a full implementation in its deliverable, because the generic "no edit tools → put the code in your deliverable" rule overrode its remit. `prompts.permissions_for` no longer gives that rule to DISCOVERY and DESIGN agents, and a test covers it (261 passed).

---

## 1. Executive summary

Sati has a good engine and a thin brain.

The Python orchestrator (`sati run --executor claude-code`) is well engineered:

- One authority owns every lifecycle change.
- Every loop has a limit.
- Agent edits are made in a copy, checked, and then applied all-or-nothing.
- The Master runs the tests itself and never reports success while they fail.
- All 5 live workflows passed after 13 issues were found and fixed.

Four problems hold back the "intelligent, autonomous" goal:

1. **There are two orchestrators, and the recommended one has none of the safeguards.** The README recommends `/sati`. It re-implements the Master as prose instructions to the Claude Code session. Every round-2 fix went into the Python engine, and `/sati` has none of them:
   - no isolated workspace, no edit-conflict detection, no all-or-nothing apply;
   - no approval for deletions or for changes to test/build configuration;
   - no budget and no limits on retries or reassessment;
   - no persisted state.

   Its specialists edit the real project in parallel. The round-2 conflict between `python-developer` and `backend-developer` was caught safely by the engine. Under `/sati` it would silently overwrite files.
2. **Agent selection is keyword matching, and it often misfires.** The `/sati` path always uses the keyword analyzer. In 7 realistic probe requests:
   - 3 selected **no agent at all**, for example "Make the checkout flow faster and more secure";
   - "Why is the login page slow?" became a code-change plan running 5 agents, 3 of them on Opus.

   The Master in `/sati` is already a top-tier model, so it can make or check the selection at almost no extra cost. Today it is told to follow the keyword plan word for word.
3. **The 202 agents are mostly labels, not specialists.** Each agent's whole description is generated from one pattern: `"<Name> (<domain>); handles: <keywords>"`. Every agent gets the same prompt template. The 5 live workflows used only 20 distinct agents. Specialist quality comes from the model, not from the catalog. The fix is to deepen the agents that are actually used, not to add more.
4. **Nothing survives an interruption, and nothing is learned automatically.**
   - Run state lives in memory, or in the chat for `/sati`.
   - The only persistent knowledge is the last 10 architecture summaries.
   - Every past failure lesson was written into the prompts or regexes by hand after an audit. Examples are the runtime note, the stale-xfail hint and the locked-file hint.

**Do first:**

- Make `/sati` safe. In the short term, run edit-capable agents one at a time and port the round-2 rules. Later, make `/sati` a thin front end for the Python engine.
- Let the Master choose the agents.
- Classify the intent of each request: question, diagnosis or change.
- Stop AUTO mode from approving irreversible actions.

None of these needs a new agent or an API key.

| Assessment | `sati run` (Python engine) | `/sati` (slash command) |
|---|---|---|
| Maturity (see scale in §8) | **Level 3: self-validating**, partly Level 4 | **Level 2: orchestrated, human-gated** |
| Autonomy | High inside one run. A human is needed only for sensitive actions and when tests are still red after 2 remediation rounds. | Low. Plan approval every time, and behaviour depends on the session following prose. |
| Live evidence | 5/5 workflows pass, 202/202 agents respond in role | **None recorded** |
| Biggest gap | Agent selection quality; no resume | Missing every safeguard listed above |

---

## 2. Existing system architecture

```
                         ┌─────────────────────────── Path A: /sati (recommended in README) ──────────────────────────┐
 user ── /sati <task> ──►│ Claude Code session = Master (prose rules in ~/.claude/commands/sati.md)                   │
                         │   1. Bash: python -m sati plan --json   (heuristic analyzer only)                          │
                         │   2. ask user to approve the plan                                                          │
                         │   3. Agent tool, per stage, parallel: sati-specialist(-readonly), model alias from the plan  │
                         │      → edits the REAL project directly                                                     │
                         │   4. retry once on opus · `sati agent --json <need>` for extra expertise (≤8)               │
                         │   5. Master runs tests via Bash → build-error-resolver → re-test once                      │
                         └────────────────────────────────────────────────────────────────────────────────────────────┘

                         ┌─────────────────────────── Path B: sati run (Python engine) ───────────────────────────────┐
 user ── sati run ──────►│ analyzer (heuristic | claude-code | claude-API) → apply_selection_policy (companion rules) │
                         │ planner: phases DISCOVERY→DESIGN→BUILD→VERIFY→RELEASE, parallel within a phase             │
                         │ MasterOrchestrator (only owner of the lifecycle state machine)                             │
                         │   per agent: route model → build context → cache → limits → token grant → execute         │
                         │   executor: lean `claude -p` (no plugins/MCP; ~9K vs ~136K tokens), temp workspace copy     │
                         │   settle: validate → approval gate → conflict check → atomic apply → remember              │
                         │   reassess (requested expertise, overlap-aware, ≤8) → Master test run → remediation ≤2     │
                         │ report: SUCCESS only if every agent completed AND last test run passed AND changes applied │
                         └────────────────────────────────────────────────────────────────────────────────────────────┘
 Shared: catalog.py (202 specs) · registry.py · prompts.py · contract.py (JSON schema) · policy.py (essential agents)
 Persisted (only with --state-dir): cache.json (results, 7-day TTL), knowledge.json (≤10 architecture decisions)
```

**Agent hierarchy.** There is one Master. Below it are 202 catalog entries in 13 domains:

| Domain | Agents |
|---|---|
| devops | 24 |
| quality | 22 |
| product | 20 |
| backend | 17 |
| ai | 15 |
| architecture | 14 |
| code-quality | 14 |
| data | 14 |
| docs-and-delivery | 13 |
| frontend | 13 |
| design | 12 |
| mobile | 12 |
| security | 12 |

In `/sati` mode, these entries run as just two real Claude Code agent definitions: one read-only and one that can edit. An agent's identity is its system prompt text and nothing else.

---

## 3. Complete agent audit

### 3.1 What an agent actually is

`catalog.build_specs` (`sati/catalog.py`) builds every agent from one row: an id, its trigger keywords, an optional phase override and an optional tier override. Its whole description is:

```
description = f"{name} ({domain}); handles: {triggers.replace(' ', ', ')}"
```

`prompts.agent_system_prompt` then wraps the description in one shared template. For example, the full remit of `python-developer` is *"Python Developer (backend); handles: python, …"*.

**Consequences**

- Round 2 found "202 / 202 operational". That proves the template plus each role name produces valid on-role output. It does **not** prove that the specialisation adds value. A generic "backend developer" prompt would likely pass the same checks.
- Agents carry no checklists, no definition of done, no standards for their domain, and no known pitfalls. The only exceptions are pitfalls the Master adds globally: the runtime note, the xfail hint and the locked-file hint.
- Across 5 live workflows, only **20 distinct agents** ran:
  - most often (3 runs each): `unit-testing-agent`, `requirements-analyst`, `python-developer`, `code-review-agent`, `appsec-reviewer`;
  - 2 runs each: `backend-developer`, `secrets-manager`;
  - 13 others ran once.

  About 180 entries have never contributed to a real task.

### 3.2 Duplicates and overlap

| Overlap | Handled? |
|---|---|
| Framework variants of one role: 17 backend, 13 frontend, 12 mobile agents | Yes. `CAPPED_DOMAINS` keeps the top match per domain plus any strong match. |
| `documentation-agent` / `technical-writer` / `onboarding-guide-writer` | Yes, through `OVERLAP_GROUPS` (added after round 1). |
| `backend-developer` / `full-stack-developer` / `feature-implementer` / `api-developer` | Partly. They share the capped backend domain, but the capping treats *responsibility* overlap and *framework* overlap the same way. |
| `web-performance-engineer`, `mobile-performance-engineer`, `pwa-developer` inside capped domains | **Incorrectly capped.** These are distinct responsibilities, but they lose to the frontend/mobile developer unless they match strongly. |
| `unit-testing-agent`, `test-automation-engineer`, `regression-tester`, `qa-manager` | Not grouped. This has not caused a conflict yet, because VERIFY agents only edit tests. |

**Recommendation:** do not delete or merge catalog entries, because the registry count is checked deliberately. Instead:

- move the three performance and PWA roles out of the domain cap, using an explicit `UNCAPPED` set;
- add a `general-implementer` overlap group for `backend-developer`, `full-stack-developer`, `feature-implementer` and `api-developer`.

### 3.3 Agent permissions

| Path | Read-only phases | Edit phases | Shell | Spawn agents |
|---|---|---|---|---|
| `sati run` | Enforced by tools (`Read,Grep,Glob`) | Edits happen in a temp copy. The Master applies them after validation and approval. | Never | Never |
| `/sati` | Enforced by the `sati-specialist-readonly` definition | `sati-specialist` edits **the real project** | Never | Never (no Agent tool) |

In `/sati`, VERIFY-phase agents are told not to change production code. That is an instruction only: the agent has Edit and Write on every file. In `sati run` the rule is equally instruction-only, but the Master sees the diff before applying it, so a breach is at least visible.

---

## 4. Master Orchestrator assessment

### 4.1 Strengths (verified in code and tests)

- **Single authority.** `_set` is the only caller of `lifecycle.transition`, and illegal transitions raise (`lifecycle.py`).
- **Every loop is bounded:**
  - `max_attempts=2`;
  - an identical repeated failure is escalated and stopped;
  - `max_added_agents=8`;
  - `max_remediation_rounds=2`;
  - each agent gets `--max-turns 12` and a 900 s timeout.
- **Failure handling is complete.**
  - Executor exceptions become `FAILED` with the error recorded.
  - Retries climb one model tier.
  - Edit conflicts retry on the same tier.
  - When an essential check fails or is skipped, it is always escalated (`_stop_failed`, `_refuse`, `_stop_remaining`).
- **Safe application of edits** (`workspace.py`, `_apply_changes`):
  - path-safety checks;
  - conflict detection against the live project;
  - all-or-nothing apply with restore on failure;
  - deletions and test/build-config changes need separate approval.
- **Honest success.** `succeeded` requires all three of the following (round-2 fixes):
  - every agent completed;
  - the last Master test run passed;
  - a planned build actually applied changes.
- **Cost controls:**
  - a token budget with a reserve for essential checks;
  - a spend limit that needs approval to exceed;
  - tier routing that never downgrades essential agents;
  - a fingerprinted result cache;
  - lean sessions measured at ~9K tokens against ~136K for a default session.

### 4.2 Weaknesses

| # | Weakness | Evidence |
|---|---|---|
| M1 | The default analyzer is keyword matching, and `/sati` can use nothing else | `sati.md` step 1 has no `--analyzer` flag. All 5 round-2 workflows logged `Analyzer: heuristic`. See the probes in §4.3. |
| M2 | No intent classification | Questions and diagnoses become BUILD plans. `apply_selection_policy` then adds testing and review agents automatically. |
| M3 | An empty plan is accepted silently | `sati plan --json "Fix the typo in README.md"` returns `"stages": []` with exit code 0. `sati.md` does not say what to do then. |
| M4 | Validation checks structure only | `_validate` checks only *blocked* and *empty*. No agent output is ever checked against the user's objective or acceptance criteria. Only the tests and the code-review agent check substance. |
| M5 | No run journal and no resume | `_Session` exists only in memory. An interrupted run leaves its applied edits with no record of which stage finished. |
| M6 | No limit on the whole run | Each agent has a timeout. A run with 8 added agents and 2 remediation rounds can last more than 3 hours, at 900 s × ~15 sessions. |
| M7 | AUTO mode approves everything | `ApprovalGate.check` in AUTO returns `True` for `production_deployment`, `destructive_db_operation`, `financial_transaction` and `external_communication`. |

### 4.3 Routing probes (heuristic analyzer, this session)

| Request | Selected | Verdict |
|---|---|---|
| Fix the typo in README.md | **0 agents** | Miss |
| Why is the login page slow? | auth-agent, performance-optimiser, api-security, unit-testing, code-review (BUILD+VERIFY, 3 on Opus) | **Wrong intent.** A question became a code change. |
| Add pagination to the /users endpoint in api.py | requirements-analyst, python-developer, unit-testing, code-review | Good |
| Refactor the payment module and remove dead code | refactoring-agent, dead-code-cleaner, unit-testing, code-review | Good. The cleaner is gated by `file_deletion`. |
| Explain how the orchestrator retries failed agents | **0 agents** | Miss. Should be answered directly or by one read-only agent. |
| Make the checkout flow faster and more secure | **0 agents** | Miss |
| Update the dependencies | dependency-auditor only | **Unsafe.** A change with no implementer and no tests. |

---

## 5. Strengths and weaknesses (consolidated)

**Working correctly:**

- the lifecycle state machine;
- bounded retries and reassessment;
- workspace isolation and all-or-nothing apply (`sati run`);
- tests run by the Master, with automatic remediation;
- honest SUCCESS / INCOMPLETE reporting;
- lean, plan-billed sessions with API keys removed from the environment;
- the cost-aware router;
- the fingerprinted cache;
- phase-filtered context digests;
- 94% test coverage.

**Poorly configured:**

- `/sati` relies on keyword selection alone (M1);
- AUTO mode approves irreversible actions (M7);
- three distinct roles are wrongly capped (§3.2);
- `/sati` asks for plan approval even for trivial, read-only plans.

**Missing:**

- intent classification (M2);
- a Master-level choice or check of agent selection;
- acceptance criteria and a final check against the objective (M4);
- a run journal and resume (M5);
- a limit on the whole run (M6);
- a persistent run history (metrics are written only with `--metrics-out`);
- lessons learned from failures;
- a regression suite for routing.

**Duplicated:**

- the whole orchestration logic, once in Python and once as prose in `sati.md`, with diverging guarantees;
- the overlapping roles in §3.2.

**Unnecessary complexity:**

- 202 catalog entries where about 20 do the real work. Keeping them is harmless (unselected agents cost nothing), but the size gives a false sense of capability;
- three executors, one of which (`claude`, the API one) is outside the no-API-key goal. It is fine to keep as an option.

**Could cause failures:**

- `/sati` parallel edits to the real project;
- empty plans;
- intent misrouting;
- a context conflict in the Master session (§10.3).

**Blocks autonomy:**

- plan approval on every `/sati` run;
- no resume;
- no risk tiers between "ask everything" and "approve everything".

---

## 6. Missing capabilities, with value case

Only features that solve an observed problem are listed. **None requires a new agent.**

| Feature | Problem solved | How it works | Agents involved | New agent? | Complexity | Limits and dependencies |
|---|---|---|---|---|---|---|
| Intent classifier | Questions become builds (probe 2); "explain" selects nothing | Rules for question/diagnose/change/docs in `analyzer.py`; the Master confirms or overrides in `/sati` | Master | No | Low | Rules miss cases; the Master check covers them |
| Master-led selection | 3 of 7 probes selected 0 agents | `plan --json --candidates` gives a shortlist; the Master picks; `plan --json --agents a,b` applies the companion policy | Master, registry | No | Medium | Needs a routing regression suite to stop drift |
| Acceptance check | Output is never checked against the objective | `requirements-analyst` emits numbered criteria; `code-review-agent` receives them and reports pass/fail per criterion; the Master fails the run on unmet ones | requirements-analyst, code-review-agent | No | Medium | Criteria quality depends on the analyst; LOW tasks derive criteria from the request |
| Run journal + resume | Interrupted runs are lost; `/sati` loses state when the chat is compacted | Append-only `.sati/runs/<id>.jsonl` (events, applied files, stage pointer); `sati resume <id>` | Master | No | Medium | Resume replays only stages that never finished; a half-applied state cannot happen because apply is all-or-nothing |
| Run history and observability | Metrics exist only with a flag; no trend across runs | Always write the report and metrics to `.sati/runs/<id>.json`; `sati history` | Master, monitoring | No | Low | Local only |
| Lessons store | Failure fixes are hand-coded after audits | `.sati/lessons.json`: an error-signature regex mapped to advice; injected into remediation notes on a match; new candidates proposed from escalations, **human-approved** | Master, build-error-resolver | No | Medium | Not self-modifying; a human curates entries to avoid storing wrong lessons |
| Routing regression suite | Selection changes are not guarded | `tests/test_routing_golden.py`: about 30 requests mapped to expected must-include / must-exclude sets | n/a | No | Low | Keeps the heuristic honest; does not test the Master's choices |
| Run-level deadline | Runs can last hours (M6) | `--max-run-minutes`; stop the remaining stages and escalate essential checks | Master | No | Low | n/a |

Rejected as not worth it now, because no observed problem calls for them:

- scheduling;
- event-driven triggers;
- agent health checks (the audit command already covers this);
- a quality-scoring model;
- extra monitoring or security agents.

---

## 7. Intelligence enhancement recommendations

Each item says what the platform supports **today** and what needs new code.

### A. Orchestration

| Capability | Status | Recommendation |
|---|---|---|
| Dynamic agent selection | Keyword-based | **Master-led selection** (§6). The `/sati` Master is already Opus-class and has the request in context, so choosing from a ~30-row shortlist costs a few hundred tokens and needs no extra session. |
| Context-aware routing | Missing | The intent classifier routes to one of these templates: *answer directly* (no agents), *read-only investigation*, *change*, *docs*. |
| Task decomposition | Phase grouping only | Sufficient. Decomposition inside a phase is left to the agent's own reasoning. Do not add a decomposer agent. |
| Dependency-aware execution | Phases run in order; reassessment slots new agents into the right phase | Already implemented (`_schedule`). |
| Parallel execution | Within a phase; `max_concurrency` | Keep. In `/sati`, **serialise edit-capable agents** until conflict detection exists there. |
| Reassignment | A retry climbs a tier; requested expertise adds agents | Add: when an agent fails twice, the Master may give the task to the domain generalist (e.g. `python-developer` → `backend-developer`) instead of stopping. Low complexity. |

### B. Reasoning

| Capability | Status | Recommendation |
|---|---|---|
| Plan before execute | Discovery and design phases exist for MEDIUM/HIGH complexity | Keep. For LOW complexity, the BUILD agent's own planning is enough. |
| Self-reflection and self-criticism | None as a separate step | **Do not add a reflection pass per agent**: it doubles tokens. Use cross-agent validation (next row), which already exists. |
| Independent verification | `code-review-agent` + tests run by the Master | Strengthen with the acceptance check (§6), so review checks *substance against the criteria*, not only style. |
| Contradiction detection | None | Cheap version: the Master compares SUMMARY claims with the actual diff, e.g. "added tests" with no test file changed. That is a rule in `_check_delivery`. |
| Confidence | None | Add an optional `confidence: low/medium/high` to `EXECUTOR_SCHEMA`. A `low` answer from a non-essential agent triggers review. A `low` answer from an essential agent is escalated. |
| Evidence-based decisions | The test outcome decides success | Keep. Tests are the strongest evidence available. |

### C. Adaptive intelligence (platform limits)

- **Not possible today:** agents cannot change their own persistent instructions. Every `claude -p` session and `/sati` subagent starts fresh. Claude Code has no built-in learning across runs for these sessions.
- **Possible with small infrastructure:**
  - the lessons store (§6);
  - run history (§6);
  - a routing-outcome log: for each run, record the selected agents, which ones produced applied changes, and which were requested later. A weekly `sati history --routing` report shows agents that are always added later (missing companion rules) and agents that never contribute (selection noise).

  A human turns these into catalog or policy changes. That is the honest form of "learning".

---

## 8. Autonomy assessment

**Maturity scale used**

| Level | Meaning |
|---|---|
| L1 | Scripted |
| L2 | Orchestrated with human gates |
| L3 | Validates itself: tests and checks decide success |
| L4 | Heals itself: classifies failures, remediates, resumes after interruption |
| L5 | Improves itself: outcomes change future behaviour under supervision |

**Where Sati is now**

- `sati run` is at **L3**. It has the remediation part of L4, but no resume, and failures are classified only for two regex classes (xfail, locked file).
- `/sati` is at **L2**.

**Target lifecycle and current gaps**

| Step | `sati run` today | `/sati` today | Target |
|---|---|---|---|
| Understand | Keywords | Keywords | Intent + Master check |
| Plan | Automatic | Automatic, then **user approval every run** | Automatic. Ask only when the risk policy says so. |
| Select agents | Automatic | Automatic | Master-led, with policy applied |
| Execute | Automatic, isolated | Automatic, **not isolated** | Isolated on both paths |
| Validate | Structure + tests | Structure + tests (prose) | + acceptance criteria |
| Fix errors | ≤2 remediation rounds, with hints | 1 round, no hints | ≤2 rounds + lessons store |
| Revalidate | Yes | Yes | Yes |
| Deliver | Report | Prose report | Report + run record |
| Resume after interruption | No | No | Journal |

**Risk-based autonomy policy (proposed)**

| Risk | Trigger | Behaviour |
|---|---|---|
| Low | Plan has only read-only phases, or BUILD/VERIFY with no gated agent and no sensitive action | Run automatically; no plan approval |
| Medium | Code changes to non-execution files, a remediation round, an essential check retried | Run with internal validation (tests + review + acceptance check); report afterwards |
| High | `file_deletion`, `execution_config_change`, `architecture_change`, `security_decision`, budget overrun | Ask the human (current REVIEW behaviour) |
| Irreversible | `production_deployment`, `destructive_db_operation`, `financial_transaction`, `external_communication` | **Always ask, even in AUTO mode**. AUTO currently approves these (M7). |

---

## 9. Reliability and self-healing recommendations

| Mechanism | Status | Recommendation |
|---|---|---|
| Failure classification | Partial: model error / schema / blocked / conflict / test failure; regex hints for xfail and locked files | Make it a named `FailureClass` enum covering: transient (timeout, 429, session limit), schema, blocked, conflict, test-red, environment (command not found). Choose retry behaviour per class: transient → backoff and retry on the same tier; schema → climb a tier; environment → escalate at once. |
| Retry policy | 2 attempts, backoff, tier climb, identical-failure stop | Good. Only add the class-aware policy above. |
| Timeouts | Per agent (900 s) | Add a run-level deadline (M6). |
| Duplicate prevention | Overlap groups, `match not in session.runs` | Good. Extend the overlap groups (§3.2). |
| Checkpoint / resume | None | Run journal (§6). |
| Fallback agents | None | Fall back to the domain generalist on a second failure (§7A). |
| Output validation | Schema, placeholder rejection, blocked/empty | + acceptance check, + diff-vs-claim check. |
| Independent verification | Code review + tests by the Master | Keep. These are the right verifiers. |
| Hallucination detection | Indirect: tests, the applied-diff check | The diff-vs-claim check covers the most damaging case: claims of work that was not done. |
| Deadlock / infinite-loop prevention | All loops bounded; stages run strictly in order; no agent can spawn agents | **Already sufficient.** No change needed. |
| Task-completion monitoring | `succeeded` + `undelivered` | Good. Write it to the run record. |

---

## 10. Context engineering improvements

### 10.1 Current design (good)

| Element | Design |
|---|---|
| Isolation | Each agent is a fresh session. In `sati run` it has no plugins, MCP servers, user settings or slash commands. |
| Inheritance | Only digests from relevant phases (`RELEVANT_PHASES`), the last 8 items at most, condensed by `CommunicationOptimiser`. |
| Shared project context | ≤10 frozen architecture decisions per run (`begin_run` snapshot). |
| File retrieval | BUILD/VERIFY agents get up to 3 keyword-ranked file excerpts of ≤1,500 chars. |
| Critical instructions | Permissions, runtime, sensitive-action rules and the output discipline are in every prompt. |

### 10.2 Gaps

1. **Structured handover is missing.** Downstream agents receive an 80-word summary. Design decisions, interfaces and file paths are lost unless they fit in it. Add a short `handover` field to the schema (≤120 words: decisions, interfaces, files touched, open issues). The Master forwards it instead of the summary. The token cost is about the same, and the content is much more precise.
2. **File excerpts start at the first keyword hit.** That is often an import line. Agents with Read/Grep can fetch files themselves, so prefer a *file list with matching line numbers* (~100 tokens) over 3 × 1,500-character excerpts (~1,100 tokens). Measure before switching; this is a token item, not a correctness item.
3. **The knowledge store records only architecture-domain summaries.** It should also record:
   - the confirmed test command;
   - the project language/runtime;
   - accepted conventions (e.g. "tests live in `tests/`, use pytest").

   These are the facts agents rediscover in every run.

### 10.3 Master session context (affects `/sati`)

The `/sati` Master is the user's full Claude Code session. In this session it loaded:

- the global `CLAUDE.md` (Ruflo: "use swarm_init, agent_spawn");
- the ECC `agents.md` rules ("Immediate Agent Usage, no user prompt needed: use ecc:planner / ecc:code-reviewer / ecc:tdd-guide");
- a pre-Bash "Fact-Forcing Gate" hook;
- 300+ skills.

The ECC and Ruflo rules directly contradict `sati.md` ("Never activate agents outside the plan"). Which instruction wins depends on the model. **Fix:** add an explicit precedence line to `sati.md`:

> "While running this command, these instructions override any global rule that asks you to launch other agents, swarms or reviewers."

Not verified: whether `sati-specialist` subagents inherit `CLAUDE.md`. `sati run` avoids the question with `--setting-sources project`.

---

## 11. Token optimisation strategy

Measured baseline (round 2):

- 35 workflow calls cost ≈ $2.49 at API list price;
- wf2 (full-stack CRUD) used 13 calls and 79,746 output tokens;
- lean sessions cut per-call overhead from ~136K to ~9K input tokens.

These are the largest wins left, in order:

1. **Stop wasted plans** (biggest win). The probe "Why is the login page slow?" plans 5 sessions, 3 of them Opus, for a question the Master could answer by reading two files. Intent classification plus Master-led selection removes whole sessions, not tokens inside them.
2. **Answer directly when possible.** In `/sati`, when the intent is *question/explain* and the scope is small, the Master answers itself and starts no agents.
3. **Scale effort to complexity.** Set `--max-turns` by complexity (LOW 6, MEDIUM 12, HIGH 16) instead of a flat 12.
4. **Skip `requirements-analyst` for LOW.** It is added only for non-LOW BUILD work through companion rules, but a keyword match on "add"/"implement" adds it anyway (probe 3). It is an essential agent, so instead of removing it, derive the acceptance criteria inline for LOW requests and keep the analyst for MEDIUM/HIGH.
5. **Structured handovers** (§10.2) replace free-text digests at the same size, with fewer follow-up reads.
6. **Keep:** essential checks are never skipped or downgraded. The policy is already correct.

Not recommended:

- a reflection pass per agent;
- an extra analyzer session in `/sati` (the Master is already the analyzer);
- shrinking test or review work.

---

## 12. Recommended future architecture

Keep the existing agents, catalog, engine and state machine. The change is in **who decides** and **which path enforces the guarantees**.

```
user task
   │
   ▼
┌──────────────────────────── Master (Claude Code session in /sati, or MasterOrchestrator in sati run) ─────────────┐
│ UNDERSTAND  intent = answer | investigate | change | docs | release      (rules + Master check)                    │
│      └─ answer & small scope ──► Master answers directly, no agents ──────────────────────────────► DELIVER        │
│ PLAN        sati plan --json --candidates  → Master picks → sati plan --json --agents …  (policy + companion rules) │
│ RISK        risk = max(agent gates, plan phases) → low: go · medium: go+validate · high/irreversible: ask         │
│ EXECUTE     ONE engine: sati run (isolated workspaces, conflict check, atomic apply, budgets, journal)            │
│             /sati drives it: `sati run --journal … --approvals pending.json`, resumes after each human answer     │
│ VALIDATE    schema → diff-vs-claim → Master test run → acceptance criteria (code-review-agent)                     │
│ FIX         class-aware retry · generalist fallback · build-error-resolver ≤2 rounds + lessons store              │
│ DELIVER     report + .sati/runs/<id>.json (metrics, routing outcome, escalations)                                 │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
        context to each agent: request + objective + permissions + runtime + project facts
                               + structured handovers from relevant phases + file pointers
```

**How it runs, end to end**

1. The Master classifies the request. If it is a small question, it answers itself.
2. Otherwise the engine proposes a shortlist of candidate agents. The Master chooses from it and the engine applies the companion rules: tests and review for code, API security for auth, and so on.
3. The risk policy decides whether to ask the user. For most coding tasks it does not ask.
4. The engine runs the stages in isolated workspaces, journalling every event.
5. Agents hand over structured notes. The Master applies approved diffs and runs the tests.
6. On red tests, the resolver is given matching lessons.
7. At the end, `code-review-agent` checks the acceptance criteria.
8. The run record is written. If the process dies, `sati resume` continues from the last finished stage.

**Why not rebuild:** every component above already exists, or is a small extension of one: the analyzer, `apply_selection_policy`, `ApprovalGate`, `_validate`/`_check_delivery`, `ContextManager` and the monitor. The only structural change is making `/sati` delegate to the engine instead of duplicating it.

---

## 13. Prioritised implementation roadmap

### Priority 1: Critical (reliability, correctness, safety)

**P1.1 Make `/sati` safe now (prompt-only stop-gap)**

- **Problem.** `/sati` specialists edit the real project in parallel with no conflict detection. It also lacks the remediation cap, the xfail/locked-file hints, empty-plan handling, and precedence over conflicting global rules.
- **Solution.** Edit `COMMAND_TEMPLATE` in `integration.py`, then run `sati install-command --force`:
  - run edit-capable agents (`sati-specialist`) **one at a time**; read-only agents stay parallel;
  - allow ≤2 remediation rounds;
  - include the two hints;
  - if `stages` is empty, answer directly or ask one clarifying question;
  - add the precedence line from §10.3;
  - ask before deleting a file or changing `conftest.py`, `pyproject.toml`, `package.json` or CI config (mirror `workspace.execution_config_paths`).
- **Affected:** `integration.py`, `~/.claude/commands/sati.md` (regenerated), `tests/test_orchestrator.py` or the integration tests.
- **Dependencies:** none. **Complexity:** Low.
- **Expected improvement:** removes the silent-overwrite risk and brings `/sati` to round-2 parity on rules.
- **Acceptance criteria:**
  - unit tests assert the new clauses are in `command_text()`;
  - a live `/sati` run of wf1 and wf2 completes with tests green and no lost edits;
  - this is the first recorded live `/sati` evidence.

**P1.2 Irreversible actions always need approval**

- **Problem.** AUTO mode approves production deployment, destructive DB operations, payments and external communication (M7).
- **Solution.** In `approval.py`, add `ALWAYS_ASK = {PRODUCTION_DEPLOYMENT, DESTRUCTIVE_DB_OPERATION, FINANCIAL_TRANSACTION, EXTERNAL_COMMUNICATION}`. `check()` asks the approver for these in every mode. With `DenyAllApprover` they are denied.
- **Affected:** `approval.py`, `tests/test_core.py`. **Complexity:** Low.
- **Acceptance criteria:** a test shows AUTO mode denies `production_deployment` under `DenyAllApprover`, and the other actions are still auto-approved.

**P1.3 Intent classification and safe empty plans**

- **Problem.**
  - Questions become builds.
  - "Update the dependencies" runs no implementer and no tests.
  - An empty plan exits 0 silently.
- **Solution.**
  - Add `intent` to `TaskAnalysis` with the values answer / investigate / change / docs / release. Rules: a question mark, why/how/explain/what, a no-change phrase, or a change verb.
  - `investigate` keeps only DISCOVERY/DESIGN and read-only VERIFY agents (e.g. root-cause-analyst, performance profiling) and skips the BUILD companion rules.
  - `answer` with zero agents returns a `"direct_answer": true` hint.
  - A `change` request that selects no implementer adds the domain generalist, or `feature-implementer`, plus tests.
  - An empty `change` plan exits non-zero with a clear note.
- **Affected:** `analyzer.py`, `models.py`, `contract.py` (the Claude analyzer returns intent too), `integration.py`, `planner.format_plan`.
- **Complexity:** Medium.
- **Acceptance criteria:** all 7 probes in §4.3 give a sensible plan, enforced by the golden suite in P1.4.

**P1.4 Routing regression suite**

- **Problem.** Selection quality is not tested against realistic requests.
- **Solution.** Add `tests/test_routing_golden.py` with ~30 requests, each with `must_include`, `must_exclude` and `intent`. Start with the 7 probes plus the 5 round-2 workflow requests.
- **Complexity:** Low. **Dependencies:** implement together with P1.3.
- **Acceptance criteria:** the suite passes, and any change to the catalog or analyzer that breaks routing fails CI.

### Priority 2: High value (intelligence, autonomy, efficiency)

**P2.1 Master-led agent selection in `/sati`**

- **Problem.** Keyword selection misses requests, yet a frontier model is already orchestrating.
- **Solution.**
  - `sati plan --json --candidates N` returns the keyword plan plus a shortlist: the top-scored agents per domain, plus domain generalists, plus the essential agents.
  - `sati plan --json --agents id1,id2` builds a plan from an explicit choice and still applies `apply_selection_policy`, so the companion rules stay central.
  - `sati.md` step 1: "Review the candidates; adjust only with a one-line reason per change; then build the final plan with `--agents`."
- **Affected:** `cli.py`, `integration.py`, `analyzer.py` (shortlist helper). **Complexity:** Medium.
- **Dependencies:** P1.3, P1.4.
- **Acceptance criteria:**
  - unknown ids are rejected;
  - companion agents cannot be removed through `--agents`;
  - the golden-suite requests run through `/sati` select sensibly in a live spot check of 5 requests.

**P2.2 Risk-based autonomy (no plan approval for low-risk plans)**

- **Problem.** `/sati` asks for approval on every run, while AUTO mode is all-or-nothing.
- **Solution.**
  - Add a `risk` field to the plan payload: low / medium / high / irreversible, computed from `AGENT_SENSITIVITY`, the phases and the intent.
  - `sati.md` step 2: ask only when risk ≥ high, or when the user asked to review.
  - In `sati run`, add a mode `--mode risk` that behaves like this.
- **Affected:** `integration.py`, `approval.py`, `models.OperatingMode`. **Complexity:** Low–Medium.
- **Dependencies:** P1.2.
- **Acceptance criteria:**
  - a read-only plan or a plain code change starts without a prompt;
  - any plan containing a gated agent prompts;
  - tests cover each risk class.

**P2.3 Acceptance criteria and a final objective check**

- **Problem.** Success means "tests green", even when the tests do not cover the request (M4).
- **Solution.**
  - Add an optional `acceptance_criteria: [str]` to `EXECUTOR_SCHEMA`, filled by `requirements-analyst`. For LOW requests the Master derives 1–3 criteria from the request.
  - `code-review-agent` gets the criteria and returns `criteria_results`.
  - Any unmet criterion → `FAILED` → normal retry or escalation.
  - Add a diff-vs-claim rule in `_check_delivery`: a claim of "tests added" with no test file changed is escalated.
- **Affected:** `contract.py`, `prompts.py` (bump `PROMPT_VERSION`), `orchestrator.py`, `integration.py`. **Complexity:** Medium.
- **Acceptance criteria:** a dry-run test where review reports an unmet criterion makes the run INCOMPLETE; live wf1 still passes.

**P2.4 Run journal, resume and run history**

- **Problem.** Nothing survives an interruption, and there is no history across runs (M5).
- **Solution.**
  - Write each `_set` event, each applied change and the stage pointer to `.sati/runs/<id>.jsonl`.
  - Write the final report and metrics to `<id>.json`.
  - `sati resume <id>` rebuilds the session and continues with the unfinished stages.
  - `sati history` lists past runs.
- **Affected:** `orchestrator.py` (a journal sink passed through `PlatformServices`), `cli.py`, new `sati/journal.py` (~120 lines). **Complexity:** Medium.
- **Acceptance criteria:**
  - a test kills a dry run after stage 2 and resumes it to the same final report;
  - completed agents are not re-run;
  - applied files are not re-applied.

**P2.5 Deepen the core agents (no new agents)**

- **Problem.** Agents carry no expertise beyond their name (§3.1).
- **Solution.**
  - Add an optional `remit` text in a new `sati/remits.py` for the ~20 agents used in practice. Each gets 4–8 lines: responsibilities, a definition of done, known pitfalls (e.g. unit-testing-agent: "one behaviour per test; close resources; no network").
  - `agent_system_prompt` appends it when present. All other agents are unchanged.
- **Affected:** `prompts.py`, new `remits.py`. Bump `PROMPT_VERSION`; this invalidates the cache automatically. **Complexity:** Low–Medium.
- **Acceptance criteria:**
  - rerun the round-2 workflows and compare the number of remediation rounds and review findings with round 2;
  - keep a remit only where results are no worse.

**P2.6 Context hygiene and structured handovers**

- **Problem.** The `/sati` Master has conflicting global rules (§10.3), and the 80-word summaries drop interfaces and decisions.
- **Solution.**
  - Add the precedence line (part of P1.1).
  - Add a `handover` schema field, which the Master forwards instead of the summary.
  - Record project facts (test command, runtime, conventions) in `knowledge.json`.
- **Complexity:** Low–Medium.
- **Acceptance criteria:** the number of agent Read/Grep turns per BUILD agent on rerun wf2 does not increase, and the test command is not asked for on a second run.

### Priority 3: Advanced

| ID | Feature | Problem → solution | Complexity | Acceptance |
|---|---|---|---|---|
| P3.1 | **Single engine for `/sati`** | Two orchestrators diverge → `/sati` calls `sati run --journal`. When the engine hits a high-risk action it exits with `PENDING_APPROVAL` and writes `pending.json`. The Master asks the user, then runs `sati resume <id> --approve <action>`. Specialists then run as `claude -p` (plan-billed, the same as today). | High (depends on P2.4) | wf1–wf5 pass through `/sati` with the same safeguards and results as `sati run`. `sati.md` shrinks to ~20 lines. |
| P3.2 | Class-aware failure policy | Ad-hoc regexes → `FailureClass` enum with a retry and tier policy per class (§9) | Medium | Tests per class; a transient timeout retries on the same tier |
| P3.3 | Lessons store | Hand-coded hints → `.sati/lessons.json`. Matches are added to remediation notes. New entries are proposed from escalations and need human approval. Migrate the xfail and locked-file hints into it. | Medium | The existing hint tests pass via the store; an unmatched lesson injects nothing |
| P3.4 | Generalist fallback on second failure | `STOPPED` after 2 failures → reassign to the domain generalist once | Low | A dry-run test shows `python-developer` failing twice, then `backend-developer` running |
| P3.5 | Run-level deadline | Unbounded wall-clock time → `--max-run-minutes` | Low | A test stops the remaining stages and escalates essential agents |
| P3.6 | Overlap-group corrections | §3.2 | Low | Golden suite: a "slow React page" request selects web-performance-engineer |

### Priority 4: Optional / experimental

- **Confidence field** in the schema, with review triggered on `low` (§7B). Useful only if P2.3 leaves gaps.
- **Routing-outcome analytics** (`sati history --routing`), to show agents that are always added later or never contribute. Useful after about 20 recorded runs.
- **Pointer-based file context** instead of excerpts (§10.2.2). Adopt only if a measured A/B on wf1–wf3 shows fewer tokens at equal pass rate.
- **Catalog pruning or tiering.** Mark entries never selected in N runs as `dormant`. Do not delete them: they cost nothing while unselected.

### Suggested order

1. P1.1 and P1.2 (a few hours).
2. P1.3 and P1.4 together.
3. P2.2, then P2.1.
4. P2.4, then P2.3.
5. P2.5 and P2.6.
6. P3.1 once the journal exists.

---

## 14. Risks and technical limitations

| Area | Limitation |
|---|---|
| Platform | Claude Code subagents and `claude -p` sessions cannot change their own definitions or remember anything between runs. All "learning" must go through files that the Master reads and a human curates. |
| `/sati` enforcement | Everything in `sati.md` is an instruction to a model, not code. Until P3.1, its guarantees are only as strong as the session's compliance with its instructions, and global rules compete for that compliance (§10.3). |
| Plan usage limits | Live runs share the user's plan quota. Round 2 hit 429/session limits (`*.prev-429` logs). Autonomy must treat "limit reached" as a pause and resume, not as a failure. P2.4 and P3.2 cover this. |
| Heuristic analyzer | Even with intent rules it will miss cases. That is why P2.1 puts a model in the loop where one already exists. |
| Evidence gap | This review did not re-run any live workflow. Every "works" claim refers to round-2 `sati run` evidence or to this session's unit tests. `/sati` has no live evidence. |
| Windows specifics | 8.3 short paths and file locking have already caused failures. Keep the Windows CI and the runtime note. |

---

## 15. Testing and acceptance criteria (programme level)

1. **Unit:** the existing 186 tests stay green, and coverage stays ≥ 90%. Every roadmap item adds tests first. The repo is at 94% today.
2. **Routing golden suite (P1.4):** 100% pass, run in CI.
3. **Live workflow regression:** wf1–wf5 through `sati run` after each P1 or P2 item. Each must:
   - PASS;
   - keep hidden acceptance tests green;
   - use no more calls than the round-2 baseline (4 / 13 / 6 / 5 / 7).
4. **First live `/sati` evidence (after P1.1):** wf1 and wf2 through `/sati`, with logs archived in `audit/round-3/`.
5. **Autonomy check (after P2.2):**
   - a low-risk change runs with zero human prompts;
   - a plan containing `dead-code-cleaner` prompts exactly once;
   - AUTO mode still prompts for `production_deployment`.
6. **Resume check (after P2.4):** kill a live wf2 run during VERIFY, resume it, and the result matches an uninterrupted run.
7. **Token check:** for the 7 probe requests, the total planned sessions must drop from 14 (today: 0+5+4+4+0+0+1, including wrong ones) to a set that a human reviewer judges correct, with no question-intent request planning a BUILD stage.
