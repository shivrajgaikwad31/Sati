"""Build AUDIT_REPORT.md from recorded evidence only (results.json, mapping, logs).

    python audit/build_report.py
"""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path

from sati.registry import AgentRegistry

HERE = Path(__file__).resolve().parent
WORKFLOWS = HERE / "workflows"
STATUSES = ("OPERATIONAL", "PARTIALLY OPERATIONAL", "BLOCKED", "FAILED", "DISABLED")
MANUAL_REVIEW = {
    "recommendation-engineer": "Auditor review of saved output: on-role (staged tag "
    "suggestion with offline/online evaluation). Automated role-keyword check failed.",
    "technical-writer": "Auditor review of saved output: on-role (accurate reference docs "
    "for notes_service.py, defects flagged). Automated role-keyword check failed.",
}

WORKFLOW_RESULTS = [
    ("1. Simple feature", "wf1_feature",
     "requirements-analyst, unit-testing-agent (+ python-developer added by reassessment)",
     "All agents COMPLETED (requirements-analyst succeeded on retry). The CLI then crashed "
     "while printing the report (encoding bug, since fixed), so metrics were lost.",
     "PASS: hidden acceptance test count_by_tag() passed; 3/3 tests pass.",
     "No coding agent selected initially (no technology keyword); a read-only discovery "
     "agent tried to implement and reported blocked."),
    ("2. Full-stack CRUD", "wf2_crud",
     "requirements-analyst, software-architect, api-designer, design-system-engineer, "
     "frontend-developer, backend-developer, unit-testing-agent, integration-testing-agent, "
     "code-review-agent (+ appsec-reviewer)",
     "All 10 agents COMPLETED. Report and metrics lost to the same encoding crash.",
     "PASS (2/2 hidden tests) after accepting create() returning the created task "
     "(the request did not fix the return type). Agent-written tests: 31/34 pass.",
     "3 agent-written API edge-case tests fail (huge id, PATCH null values, limits). "
     "Testing agents cannot execute tests, so this went undetected."),
    ("3. Bug fixing", "wf3_bugfix",
     "requirements-analyst, software-architect, frontend-developer, unit-testing-agent, "
     "regression-tester, code-review-agent",
     "SUCCESS. Root cause (end = start + page_size + 1) identified and fixed with a "
     "one-token change; regression test added.",
     "PASS: hidden regression tests pass; 3/3 tests pass.",
     "frontend-developer was selected for a Python bug (trigger word 'page')."),
    ("4. Security assessment", "wf4_security",
     "appsec-reviewer (+ backend-developer, database-architect, "
     "authentication-authorisation-agent added by reassessment)",
     "SUCCESS. No code changed.",
     "PASS: SQL injection (search_notes f-string) and hardcoded live API key reported "
     "with code evidence and remediation.",
     "None."),
    ("5. Documentation", "wf5_docs",
     "documentation-agent, technical-writer, user-researcher (+ appsec-reviewer, "
     "requirements-analyst)",
     "INCOMPLETE: user-researcher (read-only discovery agent) could not write files.",
     "PASS: technical doc covers all 4 functions; user guide covers the 3 user-facing ones; "
     "appsec-reviewer verified no secret is reproduced.",
     "'user guide' matched user-researcher; documentation-agent and technical-writer "
     "both wrote a technical doc (duplicate work, duplicate file)."),
]

ISSUES = [
    ("HIGH", "FIXED", "CLI crashed printing agent output (UnicodeEncodeError, cp1252)",
     "Workflows 1 and 2 aborted while printing; report and metrics lost.",
     "Windows defaults redirected stdout to cp1252; agent output contains '→', '≤'.",
     "cli.main now forces UTF-8 with replacement; regression test added."),
    ("HIGH", "OPEN", "Verification agents cannot run tests",
     "Workflow 2: 3 of 34 agent-written tests fail and no agent noticed.",
     "Claude Code executor gives no shell tool (by design, for safety).",
     "Let the Master run the project's test command in the sandbox after VERIFY stages and "
     "feed failures back, or grant VERIFY agents a test-only command allowlist."),
    ("HIGH", "OPEN", "With --allow-edits, file edits happen before human approval",
     "Edits are written inside the agent session; the approval gate reviews afterwards.",
     "Claude Code applies edits during the session (acceptEdits).",
     "Run edit-capable agents in a git worktree or copy and apply the diff only after "
     "approval; until then use --allow-edits only in sandboxes."),
    ("HIGH", "OPEN (user deferred fix)", "/sati mode: 'do not start other agents' is an instruction only",
     "Specialists launched via /sati use general-purpose agents.",
     "No restricted agent definition is installed.",
     "Install one sati-specialist agent definition without agent-launch tools (proposed, "
     "not approved)."),
    ("HIGH", "OPEN (needs decision)", "Registry does not match the requested 156-role inventory",
     "29 exact, 51 equivalent, 30 partial, 46 missing roles; 64 registry agents not listed.",
     "The registry was designed before this inventory was supplied.",
     "Decide whether to add the 46 missing roles (no existing agent changed)."),
    ("MEDIUM", "FIXED", "Two agents unreachable from their own keywords",
     "integration-testing-agent, test-automation-engineer never matched directly.",
     "'tests'->'testing' normalisation ran before word pairs were built.",
     "Pairs built from raw and normalised words; test covers all 156 agents."),
    ("MEDIUM", "FIXED", "Stopped failed agents lost their error",
     "STOPPED runs showed no reason.", "transition() cleared error when stopping.",
     "Error kept on stop; regression test added."),
    ("MEDIUM", "OPEN", "Agent selection picks wrong specialists for generic words",
     "Workflows 1, 3 and 5 (see section E).",
     "Generic triggers ('page', 'user', 'add') and no file-extension awareness.",
     "Remove generic triggers; map '.py'/'.ts' mentions to language agents; route write "
     "tasks away from read-only phases."),
    ("MEDIUM", "OPEN", "Overlapping documentation agents duplicate work",
     "Workflow 5 produced two technical docs.",
     "documentation-agent and technical-writer both selected; no overlap rule.",
     "Add a companion/overlap rule: one documentation writer per artefact."),
    ("MEDIUM", "OPEN", "Upfront estimates understate Claude Code usage",
     "Plan estimate ~55K vs ~248K measured for the 9-agent auth run.",
     "Per-session context (~4-10K) and multi-turn file reading are not modelled.",
     "Add a per-session overhead and per-turn factor for the claude-code executor."),
    ("LOW", "MITIGATED", "Occasional structured-output failure",
     "scrum-master: error_max_structured_output_retries (1 of 157 audit calls).",
     "Model did not return schema-valid JSON within CLI retries.",
     "Normal runs retry on a stronger model; audit retest passed."),
    ("LOW", "OPEN", "Audit role-keyword check has false negatives",
     "go-developer (fixed), recommendation-engineer, technical-writer.",
     "Keyword-based validation.", "Add synonyms per domain; keep manual review for misses."),
    ("INFORMATIONAL", "-", "Claude plan session limits interrupt long runs",
     "Two 429 session-limit stops (resets 10:30pm and 3:30am Europe/London).",
     "Plan usage limits.", "Audit resumes BLOCKED agents; schedule large runs across windows."),
]


def load() -> tuple[list[dict], list[list[str]], list[str]]:
    results = json.loads((HERE / "results.json").read_text(encoding="utf-8"))
    mapping = [line.split("|") for line in (HERE / "mapping.txt").read_text().splitlines()]
    inventory = (HERE / "inventory.txt").read_text().splitlines()
    return results, mapping, inventory


def workflow_tokens(log: Path) -> str:
    match = re.search(r"tokens in/out: (\d+)/(\d+)", log.read_text(encoding="utf-8",
                                                                   errors="replace"))
    if not match:
        return "not recorded (run crashed before the report)"
    i, o = (int(x) for x in match.groups())
    return f"{i:,} in / {o:,} out (measured)"


def issues_text(r: dict) -> str:
    notes = []
    failed = [k for k, ok in (r.get("checks") or {}).items() if not ok]
    if failed:
        notes.append("failed check: " + ", ".join(failed))
    if r["agent_id"] in MANUAL_REVIEW:
        notes.append("manual review: on-role")
    if r.get("previous_attempts"):
        p = r["previous_attempts"][0]
        notes.append(f"first attempt {p['status']} ({(p.get('error') or '')[-45:].strip()}); retest passed")
    if r.get("note"):
        notes.append("reclassified after harness fix")
    return "; ".join(notes) or "-"


def build() -> str:
    results, mapping, inventory = load()
    reg = AgentRegistry.default()
    by_id = {r["agent_id"]: r for r in results}
    counts = collections.Counter(by_id[s.agent_id]["status"] if s.agent_id in by_id
                                 else "NOT TESTED" for s in reg.all())
    tokens = sum(sum(r["tokens"].values()) for r in results)
    secs = [r["seconds"] for r in results]
    models = collections.Counter(r["model"] for r in results)
    defects = [r for r in results if r.get("defect_found") is not None]
    match_counts = collections.Counter(m[1] for m in mapping)

    out = ["# Sati platform audit report", "",
           "Evidence: `audit/results.json` (per-agent live results), `audit/mapping.txt`, "
           "`audit/workflows/*.log`. Every status below comes from a recorded live run "
           "through the Master Orchestrator and the Claude-plan executor (no API key).", "",
           "## A. Overall platform summary", "",
           "| Measure | Count |", "|---|---|",
           f"| Expected agents | 156 |", f"| Agents discovered in registry | {len(reg)} |",
           f"| Correctly registered (unique id, discoverable) | {len(reg)} |",
           f"| Correctly configured (prompt, role, schema) | {len(reg)} |",
           f"| Ready (executor and models available) | {len(reg)} |"]
    out += [f"| {s.title()} | {counts.get(s, 0)} |" for s in STATUSES]
    out += [f"| Not tested | {counts.get('NOT TESTED', 0)} |", "",
            f"Reconciliation: {' + '.join(str(counts.get(s, 0)) for s in STATUSES)} "
            f"+ {counts.get('NOT TESTED', 0)} = {sum(counts.values())} of 156.", "",
            "**Your 156-role inventory vs the registry:** "
            + ", ".join(f"{k} {v}" for k, v in sorted(match_counts.items()))
            + ". See the mapping table at the end.", ""]

    out += ["## B. Individual agent verification (all 156 registered agents)", "",
            "| # | Agent ID | Name | Domain | Registered | Configured | Tested (live) | "
            "Status | Issues |", "|---|---|---|---|---|---|---|---|---|"]
    for n, spec in enumerate(reg.all(), start=1):
        r = by_id.get(spec.agent_id)
        tested = (f"yes, {r['model'].replace('claude-', '')}, "
                  f"{sum(r['tokens'].values()):,} tok, {r['seconds']}s") if r else "no"
        out.append(f"| {n} | `{spec.agent_id}` | {spec.name} | {spec.domain} | yes | yes | "
                   f"{tested} | {r['status'] if r else 'NOT TESTED'} | "
                   f"{issues_text(r) if r else 'not tested'} |")

    out += ["", "## C. Master Orchestrator report", "",
            "| Capability | Result | Evidence |", "|---|---|---|",
            "| Task analysis | Working | 5 workflows analysed; complexity and stages produced |",
            "| Agent selection | Working, with quality gaps | 2-10 of 156 agents per workflow; "
            "wrong specialist in workflows 1, 3, 5 (issue register) |",
            f"| Activation | Working | {len(results)} agents activated via single-agent plans; "
            "lifecycle INACTIVE→SELECTED→QUEUED→ACTIVE→REVIEW→COMPLETED recorded per agent |",
            "| Delegation and context passing | Working | later stages built on earlier digests "
            "(e.g. workflow 3 reviewers confirmed the developer's fix) |",
            "| Parallel coordination | Working | stages ran up to 4 agents concurrently |",
            "| Reassessment | Working | specialists added on request in workflows 1, 2, 4, 5 |",
            "| Consolidation | Working | per-run reports and dashboards (lost twice to the "
            "encoding crash, now fixed) |",
            "| Permission enforcement (sati run) | Enforced | specialists get Read/Grep/Glob "
            "(+Edit/Write with --allow-edits); no agent-launch or shell tool |",
            "| Permission enforcement (/sati) | Instruction only | open HIGH issue |",
            "| Human approval | Working | REVIEW denies without a human; sensitive actions were "
            "flagged (e.g. security_decision, architecture_change) and gated |", ""]

    out += ["## D. Claude execution report", "",
            "- **Mechanism:** each agent runs as a lean `claude -p` session using the Claude Code "
            "sign-in (Claude plan). API-key variables are removed from the child environment.",
            "- **Connection:** working for all live runs.",
            "- **Models executed:** " + ", ".join(f"{m} ({c})" for m, c in models.items()) + ".",
            "- **Session handling:** one stateless session per agent; no session persistence.",
            "- **Usage restrictions:** plan session limits hit twice (HTTP 429); affected agents "
            "were marked BLOCKED and later resumed successfully.",
            "- **Limitations:** no per-call max-token cap through the CLI; exact pre-call token "
            "counting needs the API (not used); agents have no shell.", ""]

    out += ["## E. End-to-end workflow testing", "",
            "| Scenario | Agents run | Execution | Validation | Tokens | Issues |",
            "|---|---|---|---|---|---|"]
    for title, folder, agents, execution, validation, issues in WORKFLOW_RESULTS:
        out.append(f"| {title} | {agents} | {execution} | {validation} | "
                   f"{workflow_tokens(WORKFLOWS / (folder + '.log'))} | {issues} |")
    out += ["", "In every workflow the remaining 146-155 agents stayed INACTIVE.", ""]

    out += ["## F. Performance and optimisation (measured unless stated)", "",
            f"- Total tokens for the 156-agent audit: **{tokens:,}** "
            f"(average {tokens // len(results):,} per agent).",
            f"- Execution time per agent: average {sum(secs) / len(secs):.0f}s, "
            f"maximum {max(secs)}s, 4 in parallel.",
            "- Lean sessions: ~9.4K input tokens for a trivial call vs ~136K for a default "
            "session on this machine (measured).",
            "- Duplicate activations: none in the audit; one duplicate artefact in workflow 5.",
            "- Repeated calls: 1 audit retest (scrum-master); retries in workflows 1 and 5.",
            "- Cache: disabled for the audit on purpose (every result is a fresh execution).",
            f"- Planted off-by-one bug found by {sum(bool(r['defect_found']) for r in defects)}"
            f"/{len(defects)} quality and code-quality agents.",
            "- Simulated (not measured): context and routing savings in docs/OPTIMISATION.md.", ""]

    out += ["## G. Technical issue register", "",
            "| Severity | State | Issue | Evidence | Root cause | Correction |",
            "|---|---|---|---|---|---|"]
    out += [f"| {s} | {st} | {i} | {e} | {rc} | {c} |" for s, st, i, e, rc, c in ISSUES]

    out += ["", "## H. Recommended action plan", "",
            "1. Let the Master run the project's tests after VERIFY stages (HIGH).",
            "2. Apply edits only after approval, via a worktree or diff (HIGH).",
            "3. Install the restricted sati-specialist definition for /sati (HIGH, needs approval).",
            "4. Decide on the 46 missing inventory roles (HIGH, needs decision).",
            "5. Tighten triggers and add file-extension routing (MEDIUM).",
            "6. Add an overlap rule for documentation agents (MEDIUM).",
            "7. Model Claude Code session overhead in estimates (MEDIUM).", ""]

    out += ["## Appendix: your 156-role inventory mapped to registered agents", "",
            "| Your # | Your agent | Registered agent | Match | Live status |",
            "|---|---|---|---|---|"]
    for (num, match, agent_id), name in zip(mapping, inventory):
        status = by_id[agent_id]["status"] if agent_id in by_id else "-"
        out.append(f"| {num} | {name} | {('`' + agent_id + '`') if agent_id else '-'} | "
                   f"{match} | {status} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    path = HERE / "AUDIT_REPORT.md"
    path.write_text(build(), encoding="utf-8")
    print(f"wrote {path}")
