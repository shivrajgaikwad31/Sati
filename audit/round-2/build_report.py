"""Build round-2 AUDIT_REPORT.md from recorded evidence only.

Inputs (all in this folder): results.json (per-agent live results, with retest
history), mapping.txt (requested inventory vs registry), workflows/*.log,
workflows/*.metrics.json and workflows/e2e_results.txt. Run: python build_report.py
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKFLOWS = HERE / "workflows"
STATUSES = ("OPERATIONAL", "PARTIALLY OPERATIONAL", "BLOCKED", "FAILED", "DISABLED",
            "NOT TESTED")

# Each workflow's verdict is taken from its log, Master test run and hidden acceptance test.
WORKFLOW_ROWS = (
    ("wf1_feature", "Feature: count_by_tag() + unit test", "PASS",
     "Applied by python-developer; Master test run passed; hidden acceptance passed."),
    ("wf2_crud", "Full-stack CRUD, 2 live re-runs after fixes", "FAIL (agent code; verdict bug fixed)",
     "Re-run 1: hidden acceptance 2/2; 1 unexpected success (stale xfail); python-developer "
     "overlapped backend-developer and was stopped. Re-run 2: hidden acceptance 2/2; 3 "
     "conflict retries all stayed on sonnet; no overlap; but the generated tests leave "
     "SQLite connections open, so on Windows 61 of 85 tests fail at temp-dir cleanup "
     "(WinError 32) and 1 remediation round did not fix it. The run printed SUCCESS "
     "anyway - fixed. Archives: before-wf2-rerun/, before-wf2-rerun-2/."),
    ("wf3_bugfix", "Bug fix: paginate() off-by-one + regression test", "PASS",
     "Root cause found by 3 agents independently; minimal fix (removed + 1); Master tests "
     "passed; hidden acceptance passed."),
    ("wf4_security", "Security assessment, no code changes", "PASS",
     "notes_service.py byte-identical after the run; SQL injection and hardcoded key found "
     "with line evidence; 4 specialists added on reassessment."),
    ("wf5_docs", "Technical doc + user guide (re-run after fixes)", "PASS",
     "Both docs written (1,217 words), code unchanged, secret not reproduced. The 4 agents "
     "added on reassessment ran read-only, so no stray test file. 1 edit conflict, retried "
     "on the same model (haiku), not escalated. Earlier run archived in before-open-fixes/."),
)

# severity, status, title, evidence, cause, action
ISSUES = (
    ("HIGH", "FIXED", "Edit-phase agents denied all file access on Windows",
     "First wf1 rerun: every build/verify agent reported the 8.3 short path needs approval "
     "(workflows/wf1_feature.log.prev-8.3path).",
     "Agent workspaces were created under %TEMP%, which is an 8.3 short path "
     "(C:\\Users\\NAME~1) when the username has a space.",
     "claude_code.py expands the path with os.path.realpath; regression test added."),
    ("HIGH", "FIXED", "Placeholder deliverable accepted as success",
     "user-manual-writer returned deliverable 'See summary.' after its structured output "
     "failed; recorded as a completed run.",
     "parse_result accepted any string, so the retry-on-a-stronger-model path never ran.",
     "contract.parse_result rejects empty/placeholder deliverables (both backends); "
     "live retest OPERATIONAL."),
    ("MEDIUM", "FIXED", "Edit-conflict retries wasted a session on a stronger model",
     "wf2: conflicts on index.html and test_tasks.py; wf5: on the user guide. Each was "
     "detected, nothing was lost, and the retry applied on a fresh copy, but the retry "
     "climbed a model tier (sonnet to opus, haiku to sonnet).",
     "A conflict counted as a model failure for routing.",
     "Conflict retries keep the model tier (orchestrator _allocate); test fails without it."),
    ("MEDIUM", "FIXED", "Run reported SUCCESS when no change was applied",
     "First wf1 rerun: all 4 agents COMPLETED with 'apply by hand' and nothing applied.",
     "Completion was judged per agent only.",
     "With edits enabled, a planned build that applies nothing is escalated and the run is "
     "INCOMPLETE (OrchestrationReport.undelivered); read-only runs are not flagged."),
    ("MEDIUM", "FIXED", "Docs workflow left a failing test in the project",
     "wf5 (before fix): unit-testing-agent, added on reassessment, wrote "
     "test_notes_service.py with 1 test failing against the unfixed SQL injection.",
     "Added agents had full edit rights in a request that planned no code changes, and "
     "nothing ran the tests without --test-command.",
     "Agents added to a request with no BUILD stage run read-only; changed test files "
     "without a test command are escalated by name. Re-run: see workflow table."),
    ("LOW", "FIXED", "Usage-limit detection matched '429' inside numbers",
     "Workflow runner stopped on a cost of 0.0429; sati/audit.py used the same bare "
     "substring.",
     "Substring match on '429'.",
     "Whole-number match plus 'session limit'; 5 tests from real messages."),
    ("LOW", "FIXED", "Release role in a build domain got a coding task",
     "app-store-release-agent declined the mobile coding task and failed the code check.",
     "Audit tasks were per domain only.",
     "Release-phase agents in build domains get a release-readiness task; retest OPERATIONAL."),
    ("LOW", "FIXED", "Role-keyword check false negatives",
     "4 on-role agents failed role_relevant; all 4 pass live retests.",
     "Narrow role words; 'agent' was dropped even where it is the role's subject.",
     "Synonyms from verbatim outputs; generic words dropped only as an id suffix."),
    ("LOW", "FIXED", "Reassessment left most expertise requests unmatched",
     "22 '[NOTE] no registered agent' lines vs 9 matches across the workflows, e.g. "
     "'Backend Developer: fix ...' with backend-developer registered.",
     "Trigger-only scoring; any tie returned no match.",
     "Exact role names, leading role phrase weighted 3x, id words, light stemming: 14 of "
     "the 21 unique unmatched requests now resolve; 7 genuine ties are still reported."),
    ("MEDIUM", "FIXED (not yet re-run live)", "Reassessment added an overlapping implementer",
     "wf2 re-run: python-developer added beside backend-developer; 2 edit conflicts on "
     "api.py/tasks_repo.py, then STOPPED out of retries (2 wasted sessions).",
     "Reassessment ignored the planner's overlap rule; the better matcher exposed it.",
     "Reassessment skips agents in the same overlap group as one already in the run, with "
     "a NOTE naming it; test added."),
    ("LOW", "FIXED (not yet re-run live)", "Stale expected-failure marker after another agent's fix",
     "wf2 re-run: test_sec4 marked @expectedFailure became an unexpected success; the one "
     "remediation round did not clear it, so the run ended INCOMPLETE.",
     "One agent records a known defect as a test while another agent fixes it.",
     "When the failing output reports an unexpected success / XPASS, the Master tells "
     "build-error-resolver to remove the marker instead of changing the code; tests added."),
    ("HIGH", "FIXED", "Run reported SUCCESS while the final tests failed",
     "wf2 re-run 2: '[TESTS] FAILED' then 'tests still failing after 1 remediation "
     "round(s)', yet the verdict was SUCCESS and exit code 0.",
     "OrchestrationReport.succeeded checked agent states only, never the test runs.",
     "succeeded now also requires the last Master test run to pass; test added."),
    ("MEDIUM", "FIXED (live re-run pending)", "Generated code leaks SQLite connections (fails on Windows)",
     "wf2 re-run 2: 61 of 85 tests fail with PermissionError WinError 32 when temp "
     "directories are removed; build-error-resolver misdiagnosed it as a temp-dir problem.",
     "Agent output quality: connections not closed; Windows cannot delete open files.",
     "Every agent prompt now names the runtime OS/Python and says to close files and "
     "connections; a locked-file error tells the resolver a handle is still open; "
     "remediation rounds 1 -> 2 (only while tests are red). Tests added."),
    ("INFO", "NOTED", "Audit run contaminated by an unkilled runner",
     "13:07-13:19 logs archived in contaminated-13h07/; fixtures rebuilt and verified "
     "(project tests pass, hidden acceptance fails) before the clean run.",
     "Stopping the background shell did not stop its child process, and the script was "
     "edited while running.",
     "Clean run used a new script file; all workflow results above are from the clean run."),
)


def load_results() -> list[dict]:
    return json.loads((HERE / "results.json").read_text(encoding="utf-8"))


def agent_row(n: int, r: dict) -> str:
    tok = sum(r["tokens"].values())
    failed = [k for k, v in r["checks"].items() if not v]
    issues = []
    if r.get("history"):
        issues.append("retest; before: " + ", ".join(h["status"] for h in r["history"]))
    if failed:
        issues.append("failed check: " + ", ".join(failed))
    model = r["model"].replace("claude-", "")
    return (f"| {n} | `{r['agent_id']}` | {r['domain']} | {r['phase']} | {model} | "
            f"{tok:,} | {r['seconds']:.0f}s | {r['status']} | {'; '.join(issues) or '-'} |")


def main() -> None:
    results = load_results()
    counts = Counter(r["status"] for r in results)
    mapping = Counter(line.split("|")[1] for line in
                      (HERE / "mapping.txt").read_text(encoding="utf-8").splitlines() if line)
    tokens = Counter()
    for r in results:
        tokens.update(r["tokens"])
    wf_totals = {wf: json.loads((WORKFLOWS / f"{wf}.metrics.json").read_text(encoding="utf-8"))
                 ["totals"] for wf, *_ in WORKFLOW_ROWS}
    retested = [r for r in results if r.get("history")]

    out = ["# Sati platform audit report: round 2", "",
           "Evidence: `audit/round-2/results.json` (live per-agent results with retest "
           "history), `mapping.txt`, `workflows/*.log`, `workflows/*.metrics.json`, "
           "`workflows/e2e_results.txt`. Every status comes from a recorded live run on the "
           "Claude plan (no API key). This file is generated by `build_report.py`.", "",
           "## A. Summary", "", "| Measure | Count |", "|---|---|",
           f"| Agents in registry | {len(results)} |",
           f"| Tested live | {sum(counts[s] for s in STATUSES[:5])} |"]
    out += [f"| {s.title()} | {counts.get(s, 0)} |" for s in STATUSES]
    out += ["", f"Reconciliation: {' + '.join(str(counts.get(s, 0)) for s in STATUSES)} = "
                f"{sum(counts.values())} of {len(results)}.", "",
            f"Requested inventory vs registry: "
            + ", ".join(f"{k} {v}" for k, v in sorted(mapping.items())) + ".", "",
            f"End-to-end workflows: {sum(1 for w in WORKFLOW_ROWS if w[2].startswith('PASS'))}"
            f" of {len(WORKFLOW_ROWS)} pass ({sum(1 for w in WORKFLOW_ROWS if w[2] == 'PASS')}"
            " clean, the rest with findings).", "",
            "## B. Workflows (clean run)", "",
            "| Workflow | Request | Verdict | Evidence | Calls | Output tokens |",
            "|---|---|---|---|---|---|"]
    for wf, request, verdict, evidence in WORKFLOW_ROWS:
        t = wf_totals[wf]
        out.append(f"| {wf} | {request} | **{verdict}** | {evidence} | {t['calls']} | "
                   f"{t['output_tokens']:,} |")
    out += ["", "## C. Issue register", "",
            "| Severity | Status | Issue | Evidence | Cause | Action |", "|---|---|---|---|---|---|"]
    out += [f"| {' | '.join(row)} |" for row in ISSUES]
    out += ["", "## D. Retests", "", "| Agent | Before | After | Model |", "|---|---|---|---|"]
    out += [f"| `{r['agent_id']}` | {', '.join(h['status'] for h in r['history'])} | "
            f"{r['status']} | {r['model'].replace('claude-', '')} |" for r in retested]
    total_tok = sum(tokens.values())
    out += ["", "## E. Usage", "",
            f"- Agent audit: {len(results)} live calls, {total_tok:,} tokens "
            f"(output {tokens['output_tokens']:,}, cache read {tokens['cache_read_tokens']:,}, "
            f"cache write {tokens['cache_write_tokens']:,}), "
            f"{sum(r['seconds'] for r in results) / 3600:.1f} agent-hours.",
            "- Workflows: " + ", ".join(f"{wf} {t['calls']} calls" for wf, t in wf_totals.items())
            + f"; API-equivalent estimate ${sum(t['cost_usd'] for t in wf_totals.values()):.2f} "
              "(billed to the Claude plan, not charged).",
            "- Models: " + ", ".join(f"{m.replace('claude-', '')} {c}" for m, c in
                                     Counter(r["model"] for r in results).most_common()) + ".",
            "", "## F. Every registered agent", "",
            "| # | Agent | Domain | Phase | Model | Tokens | Time | Status | Notes |",
            "|---|---|---|---|---|---|---|---|---|"]
    out += [agent_row(n, r) for n, r in enumerate(results, start=1)]
    (HERE / "AUDIT_REPORT.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"wrote AUDIT_REPORT.md: {len(results)} agents, {len(ISSUES)} issues")


if __name__ == "__main__":
    main()
