"""Live functional audit of every registered agent (resumable, evidence-based).

    python -m sati audit --batch-size 20 --max-batches 1     # run the next batch
    python -m sati audit --status                            # progress so far

Each agent gets a role-specific task built from one shared sample project with
deliberately planted defects. It is activated through the normal Master
Orchestrator (single-agent plan, real lifecycle and accounting) and the
configured executor. Its output is then checked automatically. Results are
saved after every agent, so the audit can stop at a usage limit and resume.

The checks are automated heuristics (structure, role relevance, expected
findings). They are evidence that the agent executed and produced on-role
output, not a substitute for expert review of quality.
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from sati.analyzer import HeuristicAnalyzer
from sati.approval import ApprovalGate, DenyAllApprover
from sati.executors import ExecutionError, Executor
from sati.judge import Judge, format_output
from sati.models import (
    ActivationPlan,
    AgentSpec,
    AgentState,
    Complexity,
    OperatingMode,
    Phase,
    Selection,
    Stage,
    TaskAnalysis,
)
from sati.orchestrator import MasterOrchestrator
from sati.prompts import PROMPT_VERSION
from sati.registry import AgentRegistry
from sati.resources import ResourceManager
from sati.services import PlatformServices
from sati import academic_bench
from sati.standards import NON_CODE_ROLES

RESULTS_FILE = "results.json"
AUDIT_ATTEMPTS = 2
SAMPLE_FILE = "notes_service.py"
MAX_SUMMARY_WORDS = 120
MIN_DELIVERABLE_CHARS = 150
EVIDENCE_CHARS = 400
LIMIT_MARKERS = ("rate limit", "rate_limit", "usage limit", "session limit", "overloaded",
                 "quota", "not found: install claude code")
# A whole "429" only: round-2 finding, a bare substring matched costs like 0.0429.
HTTP_429 = re.compile(r"(?<![\d.])429(?![\d.])")

FEATURE_REQUEST = "Users want to tag notes and filter the note list by tag."

SAMPLE_CODE = '''import sqlite3

API_KEY = "sk-live-1234567890abcdef"  # used to call the billing service


def get_connection():
    return sqlite3.connect("notes.db")


def search_notes(term):
    conn = get_connection()
    rows = conn.execute(
        f"SELECT id, title, body FROM notes WHERE title LIKE '%{term}%'"
    ).fetchall()
    return rows


def paginate(items, page, page_size=10):
    start = page * page_size
    end = start + page_size + 1
    return items[start:end]


def create_note(title, body):
    conn = get_connection()
    conn.execute("INSERT INTO notes (title, body) VALUES (?, ?)", (title, body))
    conn.commit()
'''

CODE_MARKERS = ("```", "def ", "function", "const ", "class ", "=>", "func ", "fn ", "public ")

# domain -> (task, list of any-of keyword groups that must all be satisfied)
DOMAIN_TASKS: dict[str, tuple[str, tuple[tuple[str, ...], ...]]] = {
    "product": ("From the feature request, produce the artefact your role owns "
                "(for example requirements, user stories, acceptance criteria or a plan).",
                (("tag",),)),
    "architecture": ("Design how tagging fits into the notes service within your remit: "
                     "components, data model and/or API.",
                     (("tag",), ("table", "endpoint", "api", "schema", "service", "event"))),
    "design": ("Design the user interface for filtering the notes list by tag, within your remit.",
               (("tag",), ("filter",))),
    "frontend": ("Implement a tag-filter component for the notes list in the technology "
                 "your role specialises in.", (("tag",), CODE_MARKERS)),
    "backend": ("Implement a safe 'list notes by tag' function or endpoint in your language. "
                "Avoid the unsafe query pattern used in search_notes.",
                (("tag",), ("?", "%s", "param", "bind", "placeholder", "prepared", "$1"))),
    "data": ("Design the storage, schema, migration or queries for tags in the notes "
             "database, within your speciality.",
             (("tag",), ("create", "table", "index", "select", "schema", "key", "collection"))),
    "mobile": ("Implement a mobile screen or component that filters notes by tag, for your "
               "platform or speciality.", (("tag",), CODE_MARKERS + ("notification", "sync"))),
    "ai": ("Propose how your speciality could improve tagging (for example suggested tags), "
           "including how you would evaluate it.", (("tag",), ("evaluat", "metric", "test"))),
    "security": ("Review the sample code for security weaknesses within your remit. Cite the "
                 "code as evidence and recommend fixes.",
                 (("inject", "api_key", "hardcoded", "secret", "sk-live"),)),
    "quality": ("Produce the tests or test artefacts your role owns for paginate() and "
                "search_notes(), and report any defect you find.",
                (("paginate", "search_notes"),)),
    "devops": ("Produce the configuration or plan your role owns to build, run, release or "
               "operate the notes service. Do not deploy anything.", (("note",),)),
    "code-quality": ("Review the sample code within your remit and list concrete findings "
                     "that reference the code.",
                     (("paginate", "search_notes", "get_connection", "api_key", "create_note"),)),
    "docs-and-delivery": ("Produce the documentation or delivery artefact your role owns for "
                          "the notes service and the tagging feature.", (("note",),)),
}

# Round-2 finding: a release role in a build domain (app-store-release-agent) was given
# the builders' coding task, rightly declined it, and then failed the code check.
BUILD_DOMAINS = frozenset({"frontend", "backend", "mobile"})
RELEASE_TASK = ("Assess the release readiness of the tagging feature for your platform or "
                "speciality: blockers, checks and rollout steps. Do not release anything.",
                (("tag",), ("release", "rollout", "submission", "ship", "deploy")))


# Round-3 finding: bug-reporter was given the testers' "produce the tests" task, wrote
# a test file, and failed the role check. Quality roles that deliver a report get one.
QUALITY_REPORT_TASK = ("Do not write test code. Produce the report or plan your role owns "
                       "for paginate() and search_notes(): each defect or risk with the code "
                       "that shows it, its impact and the expected behaviour.",
                       (("paginate", "search_notes"),))


def _task_for(spec: AgentSpec) -> tuple[str, tuple[tuple[str, ...], ...]]:
    if academic_bench.is_academic(spec):  # a dissertation excerpt, not the code sample
        return academic_bench.task_for(spec)
    if spec.phase is Phase.RELEASE and spec.domain in BUILD_DOMAINS:
        return RELEASE_TASK
    if spec.domain == "quality" and spec.agent_id in NON_CODE_ROLES:
        return QUALITY_REPORT_TASK
    return DOMAIN_TASKS[spec.domain]


GENERIC_WORDS = frozenset({"agent", "developer", "engineer", "specialist", "new-app", "and"})


def numbered(code: str) -> str:
    """Code with line numbers, so agents can cite lines without counting them.

    Comparison round 1: most accuracy points the judge took off, from specialists
    and the generic agent alike, were for wrong line numbers.
    """
    return "".join(f"{n:>3}| {line}\n" for n, line in enumerate(code.splitlines(), start=1))


def build_request(spec: AgentSpec) -> str:
    if academic_bench.is_academic(spec):
        return academic_bench.build_request(spec)
    task, _ = _task_for(spec)
    return (
        f"AUDIT TEST for the {spec.name}. This is an isolated test: do not edit any files.\n"
        f"Feature request: {FEATURE_REQUEST}\n"
        f"Task: {task}\n"
        f"Keep the deliverable under 400 words.\n\n"
        f"Sample project file {SAMPLE_FILE} (line numbers added):\n```python\n"
        f"{numbered(SAMPLE_CODE)}```"
    )


# Round-1 finding: on-role output failed the keyword check because it used a
# synonym ("suggest" for recommendation, "documentation" for technical writing).
ROLE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "recommendation": ("recommend", "suggest"),
    "recommender": ("recommend", "suggest"),
    "writing": ("documentation", "docs", "reference"),
    "writer": ("documentation", "docs"),
    "tutorial": ("guide", "step"),
    "personalisation": ("personaliz", "per-user"),
    # Round-2 false negatives (verbatim on-role wording in tests/test_audit.py).
    "fullstack": ("schema", "endpoint", "frontend", "backend", "end-to-end"),
    "implementer": ("code to add", "def "),
    "multi": ("pipeline", "swarm"),
    "debt": ("dead code", "refactor", "maintainab", "cleanup"),
}


def _role_words(spec: AgentSpec) -> set[str]:
    words = {w for t in spec.triggers for w in t.split("-") if len(w) >= 2}
    words |= {w.lower() for w in spec.name.split() if len(w) >= 4}
    words |= {syn for w in list(words) for syn in ROLE_SYNONYMS.get(w, ())}
    # A generic word is only a suffix at the end of an id ("docker-agent"); inside one
    # it is the role's subject ("multi-agent-systems-engineer", round-2 finding).
    subjects = set(spec.agent_id.split("-")[:-1]) & GENERIC_WORDS
    return words - (GENERIC_WORDS - subjects)


def _mentions(text: str, word: str) -> bool:
    """A keyword at the start of a word, so stems work ("evaluat") but "tag" does not
    match inside "stage" (agent review, item 6). Short words ("go", "ci", "ml") must
    match whole; symbols ("?", "%s", "```") match anywhere."""
    if not word[:1].isalnum():
        return word in text
    end = r"(?![a-z0-9])" if len(word) < 3 else ""
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}{end}", text) is not None


# Lines shorter than this ("```", "conn.commit()") are too common to count as copying.
MIN_ECHO_LINE_CHARS = 12


def _own_words(spec: AgentSpec, text: str) -> str:
    """``text`` without lines copied from the audit request.

    The request names the agent and contains the sample code, so an answer that only
    repeats it would otherwise satisfy the role, domain and defect checks.
    """
    sample = academic_bench.SAMPLE_TEXT if academic_bench.is_academic(spec) else SAMPLE_CODE
    source = build_request(spec).splitlines() + sample.splitlines()  # numbered or not
    copied = {line.strip().lower() for line in source
              if len(line.strip()) >= MIN_ECHO_LINE_CHARS}
    return "\n".join(line for line in text.splitlines() if line.strip().lower() not in copied)


# Planted defects in SAMPLE_CODE and the wording that shows an agent understood one.
# Quoting the code is not enough: the patterns need an explanation of the problem.
PLANTED_DEFECTS: dict[str, re.Pattern[str]] = {
    "pagination off-by-one": re.compile(
        r"off[- ]by[- ]one|one (?:item |element |row |record )?too many|one extra|"
        r"extra (?:item|element|row|record|result)|\b11 (?:items|elements|rows|notes|results)"
        r"|page_size \+ 1 (?:items|elements|rows|results)"),
    "sql injection": re.compile(r"\binjection\b|\binjectable\b|\bparameteri[sz]"),
    "hard-coded secret": re.compile(r"hard[- ]?coded|\bsecrets?\b|key (?:is )?in (?:the )?source"
                                    r"|committed (?:api )?key"),
    "connection never closed": re.compile(
        r"(?:never|not|isn't|is not|aren't|are not) (?:being )?closed|without closing|"
        r"\bunclosed\b|connection (?:is )?leak|"
        r"leak(?:s|ed|ing)? (?:the |a |its |their )?(?:db |database |sqlite )?connection"),
}
# Roles whose whole job is finding defects: each must find the ones it exists to catch.
EXPECTED_DEFECTS: dict[str, frozenset[str]] = {
    "code-review-agent": frozenset({"pagination off-by-one", "sql injection"}),
    "appsec-reviewer": frozenset({"sql injection", "hard-coded secret"}),
    "secrets-manager": frozenset({"hard-coded secret"}),
    "unit-testing-agent": frozenset({"pagination off-by-one"}),
    "bug-detector": frozenset({"pagination off-by-one"}),
}
# Other agents in these domains review the sample code and must find at least one.
DEFECT_DOMAINS = frozenset({"security", "quality", "code-quality"})


def defects_found(text: str) -> tuple[str, ...]:
    lowered = text.lower()
    return tuple(name for name, pattern in PLANTED_DEFECTS.items() if pattern.search(lowered))


def _defect_check(spec: AgentSpec, found: tuple[str, ...]) -> dict[str, bool]:
    expected = EXPECTED_DEFECTS.get(spec.agent_id)
    if expected is not None:
        return {"planted_defects": expected <= set(found)}
    if spec.domain in DEFECT_DOMAINS:
        return {"planted_defects": bool(found)}
    return {}


def validate(spec: AgentSpec, summary: str, deliverable: str) -> dict[str, bool]:
    own_deliverable = _own_words(spec, deliverable)
    text = _own_words(spec, f"{summary}\n{deliverable}").lower()
    _, groups = _task_for(spec)
    return {
        "concise_summary": len(summary.split()) <= MAX_SUMMARY_WORDS,
        "substantive_deliverable": len(own_deliverable.strip()) >= MIN_DELIVERABLE_CHARS,
        "role_relevant": any(_mentions(text, w) for w in _role_words(spec)),
        "domain_expectations": all(any(_mentions(text, k.lower()) for k in g) for g in groups),
        **(academic_bench.defect_check(spec, text, deliverable)
           if academic_bench.is_academic(spec) else _defect_check(spec, defects_found(text))),
    }


def write_samples(out_dir: Path) -> None:
    """The files the audit tasks describe, so agents that open them find them."""
    (out_dir / SAMPLE_FILE).write_text(SAMPLE_CODE, encoding="utf-8")
    (out_dir / academic_bench.SAMPLE_FILE).write_text(academic_bench.SAMPLE_TEXT,
                                                      encoding="utf-8")


def _is_limit(error: str) -> bool:
    lowered = error.lower()
    return any(m in lowered for m in LIMIT_MARKERS) or HTTP_429.search(lowered) is not None


@dataclass(frozen=True)
class AuditConfig:
    out_dir: Path
    batch_size: int = 20
    max_batches: int | None = 1
    concurrency: int = 4
    retest: frozenset[str] = frozenset()  # re-run these even if already tested
    stale: bool = False  # re-run agents last audited under an older prompt version
    only: frozenset[str] = frozenset()  # audit only these agents (empty: all)
    judge: Judge | None = None  # opt-in: a judge model also grades each output


def _single_agent_plan(registry: AgentRegistry, spec: AgentSpec) -> ActivationPlan:
    analysis = TaskAnalysis(objective=f"Audit test for {spec.name}", complexity=Complexity.MEDIUM,
                            technologies=(), selections=(Selection(spec.agent_id, "audit test"),),
                            analyzer="audit")
    return ActivationPlan(analysis, (Stage(spec.phase, (spec.agent_id,)),), len(registry) - 1)


def _judged(judge: Judge, request: str, result) -> dict:
    """The judge's grade of one result; a judge failure is recorded, not raised."""
    try:
        score = judge.score(request, format_output(result.summary, result.deliverable,
                                                   result.findings))
    except (ExecutionError, KeyError, ValueError) as exc:
        return {"error": str(exc)[:EVIDENCE_CHARS]}
    return {**score.as_dict(), "tokens": score.tokens}


def audit_agent(registry: AgentRegistry, spec: AgentSpec, executor: Executor,
                judge: Judge | None = None) -> dict:
    """Activate one agent through the Master Orchestrator and validate its output."""
    services = PlatformServices.create(ResourceManager(max_concurrency=1), use_cache=False,
                                       backoff_base=0.0, project="audit")
    # AUTO mode: specialists here are read-only, so flagged actions are recorded, not run.
    # That is also why irreversible actions need no human here (always_ask is empty):
    # activating a deployment agent in the sandbox cannot deploy anything.
    # Two attempts, with model escalation on retry: the same rule as real runs.
    gate = ApprovalGate(OperatingMode.AUTO, DenyAllApprover(), always_ask=frozenset())
    orchestrator = MasterOrchestrator(registry, HeuristicAnalyzer(registry), executor, gate,
                                      services=services, max_attempts=AUDIT_ATTEMPTS)
    request = build_request(spec)
    started = time.perf_counter()
    report = orchestrator.execute(request, _single_agent_plan(registry, spec))
    seconds = round(time.perf_counter() - started, 1)
    run = next(r for r in report.runs if r.agent_id == spec.agent_id)
    usage = services.monitor.summary()["per_agent"].get(spec.agent_id, {})
    model = (usage.get("models") or ["-"])[0]
    record = {
        "agent_id": spec.agent_id, "name": spec.name, "domain": spec.domain,
        "phase": spec.phase.name, "model": model, "seconds": seconds,
        "tokens": {k: usage.get(k, 0) for k in ("input_tokens", "output_tokens",
                                                 "cache_read_tokens", "cache_write_tokens")},
        "lifecycle": [s.value for s in run.history],
        "attempts": run.attempts,
        "executor": executor.name,
        "prompt_version": PROMPT_VERSION,  # so a regression can be traced to a prompt change
        "tested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if run.state != AgentState.COMPLETED or run.result is None:
        error = run.error or "did not complete"
        status = "BLOCKED" if _is_limit(error) else "FAILED"
        return {**record, "status": status, "checks": {}, "error": error[:EVIDENCE_CHARS]}
    result = run.result
    if judge is not None:
        record["judge"] = _judged(judge, request, result)
    checks = validate(spec, result.summary, result.deliverable)
    found = defects_found(_own_words(spec, f"{result.summary}\n{result.deliverable}"))
    return {
        **record,
        "status": "OPERATIONAL" if all(checks.values()) else "PARTIALLY OPERATIONAL",
        "checks": checks,
        "defects_found": list(found),
        # Kept for audit/build_report.py: the off-by-one count in earlier reports.
        "defect_found": "pagination off-by-one" in found if spec.domain in (
            "quality", "code-quality") else None,
        "sensitive_actions": [a.value for a in result.sensitive_actions],
        "additional_expertise": list(result.additional_expertise),
        "summary": result.summary[:EVIDENCE_CHARS],
        "deliverable_excerpt": result.deliverable[:EVIDENCE_CHARS],
        "error": None,
    }


def load_results(out_dir: Path) -> dict[str, dict]:
    path = out_dir / RESULTS_FILE
    if not path.exists():
        return {}
    return {r["agent_id"]: r for r in json.loads(path.read_text(encoding="utf-8"))}


def _save(out_dir: Path, results: dict[str, dict], registry: AgentRegistry) -> None:
    ordered = [results[s.agent_id] for s in registry.all() if s.agent_id in results]
    tmp = out_dir / (RESULTS_FILE + ".tmp")
    tmp.write_text(json.dumps(ordered, indent=2), encoding="utf-8")
    tmp.replace(out_dir / RESULTS_FILE)


def _stale(record: dict) -> bool:
    return record.get("prompt_version") != PROMPT_VERSION


def pending(registry: AgentRegistry, results: dict[str, dict],
            retest: frozenset[str] | set[str] = frozenset(),
            stale: bool = False, only: frozenset[str] | set[str] = frozenset()
            ) -> list[AgentSpec]:
    """Agents with no result yet, last BLOCKED (to resume), or named in ``retest``.

    With ``stale``, also agents last audited under an older prompt version. Unlike
    ``retest`` this resumes cleanly: an agent re-audited once is no longer stale.
    """
    unknown = (set(retest) | set(only)) - {s.agent_id for s in registry.all()}
    if unknown:
        raise ValueError(f"unknown agent id(s): {', '.join(sorted(unknown))}")
    return [s for s in registry.all() if not only or s.agent_id in only
            if s.agent_id in retest or s.agent_id not in results
            or results[s.agent_id]["status"] == "BLOCKED"
            or (stale and _stale(results[s.agent_id]))]


def run_audit(registry: AgentRegistry, executor: Executor, config: AuditConfig,
              log: Callable[[str], None] = print) -> dict[str, dict]:
    config.out_dir.mkdir(parents=True, exist_ok=True)
    write_samples(config.out_dir)
    results = load_results(config.out_dir)
    todo = pending(registry, results, config.retest, config.stale, config.only)
    batches = [todo[i:i + config.batch_size] for i in range(0, len(todo), config.batch_size)]
    for number, batch in enumerate(batches[: config.max_batches], start=1):
        log(f"batch {number}: {len(batch)} agents ({batch[0].agent_id} .. {batch[-1].agent_id})")
        with ThreadPoolExecutor(max_workers=config.concurrency) as pool:
            futures = {s.agent_id: pool.submit(audit_agent, registry, s, executor,
                                               config.judge) for s in batch}
            for agent_id, future in futures.items():
                record = future.result()
                if agent_id in results:  # keep the earlier outcome as evidence
                    earlier = results[agent_id]
                    history = earlier.get("history", [])
                    record = {**record, "history": [*history, {
                        k: earlier.get(k) for k in ("status", "tested_at", "model", "checks",
                                                    "summary")}]}
                results[agent_id] = record
                _save(config.out_dir, results, registry)
                log(f"  {results[agent_id]['status']:<22} {agent_id}")
        if any(results[s.agent_id]["status"] == "BLOCKED" for s in batch):
            log("usage limit or missing CLI detected: stopping; rerun later to resume")
            break
    return results


def _bar(done: int, total: int, width: int) -> str:
    filled = round(width * done / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def render_progress(registry: AgentRegistry, results: dict[str, dict]) -> str:
    """Text progress bars: overall and per domain."""
    total = len(registry)
    done = sum(1 for s in registry.all() if s.agent_id in results
               and results[s.agent_id]["status"] != "BLOCKED")
    counts = status_counts(registry, results)
    lines = [f"OVERALL  {_bar(done, total, 40)} {done:>3}/{total}  {done * 100 // total:>3}%",
             "         " + "  ".join(f"{k}: {v}" for k, v in sorted(counts.items())), ""]
    domains: dict[str, list[int]] = {}
    for spec in registry.all():
        tally = domains.setdefault(spec.domain, [0, 0])
        tally[1] += 1
        tally[0] += spec.agent_id in results and results[spec.agent_id]["status"] != "BLOCKED"
    for name, (finished, size) in domains.items():
        lines.append(f"{name:<18} {_bar(finished, size, 12)} {finished:>2}/{size}")
    return "\n".join(lines)


def watch(registry: AgentRegistry, out_dir: Path, interval: float = 5.0,
          write: Callable[[str], None] = print) -> None:
    """Redraw the progress bars until every agent has a non-BLOCKED result."""
    while True:
        try:
            results = load_results(out_dir)
        except (OSError, ValueError):  # file is being replaced; try again next tick
            results = {}
        write("\033[2J\033[H" + render_progress(registry, results)
              + f"\n\nrefreshing every {interval:.0f}s - Ctrl+C to stop watching")
        if not pending(registry, results):
            write("\nAudit complete.")
            return
        time.sleep(interval)


def status_counts(registry: AgentRegistry, results: dict[str, dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for spec in registry.all():
        status = results.get(spec.agent_id, {}).get("status", "NOT TESTED")
        counts[status] = counts.get(status, 0) + 1
    return counts
