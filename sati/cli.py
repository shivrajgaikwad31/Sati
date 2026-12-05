"""Command line entry point.

    python -m sati plan "Add Google login to my React + FastAPI app"
    python -m sati plan --json --candidates 12 "..."        # for the /sati Master
    python -m sati run  "..." --executor dry-run --dashboard
    python -m sati run  "..." --executor claude-code --allow-edits --test-command "pytest -q"
    python -m sati resume <run_id> --approve file_deletion --executor claude-code --allow-edits
    python -m sati history | lessons | agents
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from sati.analyzer import AnalysisError, HeuristicAnalyzer, candidates
from sati.approval import ApprovalGate, ConsoleApprover, DenyAllApprover, RecordingApprover
from sati.budget import DEFAULT_RESERVE_RATIO
from sati.claude_code import DEFAULT_TIMEOUT_SECONDS, ClaudeCodeAnalyzer, ClaudeCodeExecutor
from sati.dashboard import build_metrics, render, write_json
from sati.executors import DryRunExecutor, ExecutionError
from sati.integration import DEFAULT_COMMAND_PATH, install_command, plan_payload, resolve_agent
from sati.intent import Intent
from sati.journal import RunJournal
from sati.lessons import LessonStore
from sati.usage import render_routing, render_turns, routing_table, turn_table
from sati.models import Complexity, OperatingMode, OrchestrationReport, SensitiveAction
from sati.orchestrator import MasterOrchestrator
from sati.reporting import report_status, report_summary
from sati.planner import format_plan
from sati.registry import AgentRegistry
from sati.resources import DEFAULT_MAX_CONCURRENCY, DEFAULT_TOKEN_BUDGET, ResourceManager
from sati.routing import RoutingError
from sati.services import LESSONS_FILE, PlatformServices

EXIT_INCOMPLETE, EXIT_BAD_REQUEST, EXIT_BUDGET_DENIED = 1, 2, 3
EXIT_NEEDS_APPROVAL, EXIT_PAUSED = 4, 5
EXIT_BY_STATUS = {"SUCCESS": 0, "INCOMPLETE": EXIT_INCOMPLETE,
                  "NEEDS_APPROVAL": EXIT_NEEDS_APPROVAL, "PAUSED": EXIT_PAUSED}
DEFAULT_STATE_DIR = ".sati"
TEST_COMMAND_FACT = "test command"


def _add_planning_options(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument("--analyzer", choices=["heuristic", "claude", "claude-code"],
                     default="heuristic",
                     help="claude-code uses your Claude plan; claude needs an API key")
    cmd.add_argument("--max-concurrency", type=int, default=DEFAULT_MAX_CONCURRENCY)
    cmd.add_argument("--token-budget", type=int, default=DEFAULT_TOKEN_BUDGET)
    cmd.add_argument("--reserve-ratio", type=float, default=DEFAULT_RESERVE_RATIO,
                     help="share of the budget protected for testing/security/review")
    cmd.add_argument("--state-dir", type=Path,
                     help="persist cache, decisions, lessons and run checkpoints here "
                          "(default for claude-code runs: <project>/.sati)")
    cmd.add_argument("--no-cache", action="store_true")


def _add_selection_options(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument("request")
    cmd.add_argument("--intent", choices=[i.value for i in Intent],
                     help="override the detected intent (question, investigate, change)")
    cmd.add_argument("--agents", help="comma-separated agent ids chosen by the Master; "
                                      "companion agents (tests, review) are still added")


def _add_run_options(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument("--executor", choices=["dry-run", "claude-code", "claude"],
                     default="dry-run",
                     help="claude-code runs agents on your Claude plan; claude needs an API key")
    cmd.add_argument("--allow-edits", action="store_true",
                     help="claude-code: let build/verify/release agents edit project files")
    cmd.add_argument("--agent-timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS,
                     help="claude-code: seconds per agent session")
    cmd.add_argument("--max-run-minutes", type=float,
                     help="stop starting new stages after this many minutes")
    cmd.add_argument("--mode", choices=[m.value for m in OperatingMode],
                     default=OperatingMode.REVIEW.value)
    cmd.add_argument("--non-interactive", action="store_true",
                     help="deny every sensitive action instead of prompting")
    cmd.add_argument("--pending-approvals", action="store_true",
                     help="no prompts: record sensitive actions as pending (exit 4) so the "
                          "run can be resumed with --approve")
    cmd.add_argument("--approve", action="append", default=[],
                     choices=[a.value for a in SensitiveAction], metavar="ACTION",
                     help="pre-approve a sensitive action (repeatable)")
    cmd.add_argument("--spend-limit", type=float, help="USD; exceeding it needs approval")
    cmd.add_argument("--max-model-calls", type=int)
    cmd.add_argument("--project-root", type=Path,
                     help="project to work on (default: current directory for claude-code)")
    cmd.add_argument("--source", action="append", default=[], metavar="PATH",
                     help="original file or folder no agent may change, e.g. the "
                          "dissertation (repeatable; relative to the project root)")
    cmd.add_argument("--target-journal", metavar="NAME",
                     help="record the journal the manuscript is written for")
    cmd.add_argument("--test-command",
                     help='test command the Master runs after build/verify stages, '
                          'e.g. "python -m pytest -q"')
    cmd.add_argument("--exact-token-count", action="store_true",
                     help="estimate with the provider's count_tokens endpoint")
    cmd.add_argument("--dashboard", action="store_true", help="print the optimisation dashboard")
    cmd.add_argument("--metrics-out", type=Path, help="write metrics and audit log as JSON")
    cmd.add_argument("--summary-json", type=Path,
                     help="write the run outcome (status, run id, approvals) as JSON")
    cmd.add_argument("--show-deliverables", action="store_true")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sati", description="Master Orchestrator Agent")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("agents", help="list the registered agents")
    agent = sub.add_parser("agent", help="look up one agent by id or by needed expertise")
    agent.add_argument("key")
    agent.add_argument("--json", action="store_true")
    audit = sub.add_parser("audit", help="live functional audit of the registered agents")
    audit.add_argument("--out", type=Path, default=Path("audit"))
    audit.add_argument("--batch-size", type=int, default=20)
    audit.add_argument("--max-batches", type=int, default=1)
    audit.add_argument("--concurrency", type=int, default=4)
    audit.add_argument("--agent-timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    audit.add_argument("--retest", nargs="+", default=[], metavar="AGENT_ID",
                       help="re-run these agents even if already tested")
    audit.add_argument("--stale", action="store_true",
                       help="re-audit agents last tested under an older prompt version")
    audit.add_argument("--only", nargs="+", default=[], metavar="AGENT_ID",
                       help="audit only these agents")
    audit.add_argument("--judge", action="store_true",
                       help="also have a judge model grade each output (extra plan usage)")
    audit.add_argument("--status", action="store_true", help="show progress only")
    audit.add_argument("--watch", action="store_true", help="live progress bars until done")
    compare = sub.add_parser("compare", help="specialists versus a generic agent, judged blind")
    compare.add_argument("--out", type=Path, default=Path("audit/compare"))
    compare.add_argument("--agents", nargs="+", default=None, metavar="AGENT_ID",
                         help="specialists to compare (default: ten across domains)")
    compare.add_argument("--per-domain", type=int, default=0, metavar="N",
                         help="compare N agents from every domain instead")
    compare.add_argument("--concurrency", type=int, default=2)
    compare.add_argument("--agent-timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    compare.add_argument("--repeats", type=int, default=1, metavar="N",
                         help="run each comparison N times (the keep rule needs 3)")
    compare.add_argument("--academic", action="store_true",
                         help="compare the academic agents on the dissertation excerpt")
    compare.add_argument("--status", action="store_true", help="show results only")
    install = sub.add_parser("install-command",
                             help="install the global /sati command for Claude Code")
    install.add_argument("--dest", type=Path, default=DEFAULT_COMMAND_PATH)
    install.add_argument("--force", action="store_true")
    plan = sub.add_parser("plan", help="plan a request")
    _add_selection_options(plan)
    _add_planning_options(plan)
    plan.add_argument("--json", action="store_true", help="machine-readable plan for Claude Code")
    plan.add_argument("--candidates", type=int, default=0, metavar="N",
                      help="--json: add a shortlist of N keyword matches plus generalists")
    run = sub.add_parser("run", help="run a request")
    _add_selection_options(run)
    _add_planning_options(run)
    _add_run_options(run)
    resume = sub.add_parser("resume", help="continue an interrupted or paused run")
    resume.add_argument("run_id")
    _add_planning_options(resume)
    _add_run_options(resume)
    for name, text in (("history", "list recent runs"),
                       ("lessons", "list learned and candidate remediation lessons")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--state-dir", type=Path, default=Path(DEFAULT_STATE_DIR))
        if name == "history":
            cmd.add_argument("--limit", type=int, default=20)
            cmd.add_argument("--routing", action="store_true",
                             help="per-agent usage totals across runs, to tune routing")
            cmd.add_argument("--turns", action="store_true",
                             help="tool turns per session by complexity, to tune turn limits")
    return parser


def _analyzer(args: argparse.Namespace, registry: AgentRegistry):
    agents = tuple(a.strip() for a in (getattr(args, "agents", None) or "").split(",")
                   if a.strip())
    intent = Intent(args.intent) if getattr(args, "intent", None) else None
    heuristic = HeuristicAnalyzer(registry, intent=intent, agents=agents or None)
    return heuristic, bool(agents)


def _approver(args: argparse.Namespace):
    approved = frozenset(SensitiveAction(a) for a in getattr(args, "approve", []) or [])
    if getattr(args, "pending_approvals", False):
        return RecordingApprover(approved)
    fallback = (DenyAllApprover() if getattr(args, "non_interactive", False)
                else ConsoleApprover())
    return RecordingApprover(approved, fallback=fallback)


def _source_paths(paths: list[str], project_root: Path | None) -> tuple[str, ...]:
    """``--source`` values as project-relative POSIX paths; outside paths are refused."""
    root = (project_root or Path.cwd()).resolve()
    result = []
    for raw in paths:
        path = (root / raw).resolve()
        if not path.exists():
            raise ValueError(f"--source {raw}: no such file or folder")
        try:
            result.append(path.relative_to(root).as_posix())
        except ValueError:
            raise ValueError(f"--source {raw}: must be inside the project root") from None
    return tuple(result)


def _record_academic_facts(services: PlatformServices, args: argparse.Namespace) -> None:
    """Tell every agent which files are the originals and which journal is the target."""
    if services.sources:
        services.context.remember_fact("original sources (read-only, never edit)",
                                       ", ".join(services.sources))
    journal = getattr(args, "target_journal", None)
    if journal:
        services.context.remember_fact("target journal", journal.strip())


def _build(args: argparse.Namespace, registry: AgentRegistry) -> MasterOrchestrator:
    heuristic, master_chose = _analyzer(args, registry)
    analyzer, executor, counter = heuristic, DryRunExecutor(), None
    executor_name = getattr(args, "executor", "dry-run")
    project_root = getattr(args, "project_root", None)
    if project_root is None and executor_name == "claude-code":
        project_root = Path.cwd()  # same root for agent workspaces and applied changes
    state_dir = args.state_dir
    if state_dir is None and executor_name == "claude-code":
        state_dir = project_root / DEFAULT_STATE_DIR  # checkpoints make runs resumable
    resources = ResourceManager(
        max_concurrency=args.max_concurrency, token_budget=args.token_budget,
        reserve_ratio=args.reserve_ratio, spend_limit_usd=getattr(args, "spend_limit", None),
        max_model_calls=getattr(args, "max_model_calls", None))
    if args.analyzer == "claude-code" or executor_name == "claude-code":
        if getattr(args, "exact_token_count", False):
            raise ValueError("--exact-token-count needs an API key; it is not available "
                             "with the claude-code backend")
        timeout = getattr(args, "agent_timeout", DEFAULT_TIMEOUT_SECONDS)
        if args.analyzer == "claude-code" and not master_chose:
            analyzer = ClaudeCodeAnalyzer(registry, timeout=timeout)
        if executor_name == "claude-code":
            executor = ClaudeCodeExecutor(project_root, allow_edits=args.allow_edits,
                                          timeout=timeout)
    if args.analyzer == "claude" or executor_name == "claude":
        import anthropic  # deferred: only real runs need credentials

        from sati.claude import (ClaudeAnalyzer, ClaudeExecutor, ClaudeTokenCounter,
                                 available_models)

        client = anthropic.Anthropic()
        resources.router.restrict_to(available_models(client, resources.router.available_models))
        if args.analyzer == "claude" and not master_chose:
            analyzer = ClaudeAnalyzer(registry, client=client)
        if executor_name == "claude":
            executor = ClaudeExecutor(client=client)
        if getattr(args, "exact_token_count", False):
            counter = ClaudeTokenCounter(client)
    services = PlatformServices.create(
        resources, project_root=project_root.resolve() if project_root else None,
        state_dir=state_dir, use_cache=not args.no_cache, counter=counter,
        backoff_base=0.0 if executor_name == "dry-run" else None,
        project=(project_root or Path.cwd()).resolve().name,
        test_command=getattr(args, "test_command", None),
        sources=_source_paths(getattr(args, "source", []), project_root))
    _record_academic_facts(services, args)
    if services.test_command is None and getattr(args, "allow_edits", False):
        # A command that passed in an earlier run (recorded as a project fact).
        remembered = services.context.facts.get(TEST_COMMAND_FACT)
        if remembered:
            services.test_command = remembered
            sys.stdout.write(f"Using the remembered test command: {remembered}\n")
    mode = OperatingMode(getattr(args, "mode", OperatingMode.REVIEW.value))
    minutes = getattr(args, "max_run_minutes", None)
    return MasterOrchestrator(registry, analyzer, executor, ApprovalGate(mode, _approver(args)),
                              fallback_analyzer=heuristic, services=services,
                              max_run_seconds=minutes * 60 if minutes else None)


def _print_report(report: OrchestrationReport, show_deliverables: bool) -> None:
    out = sys.stdout.write
    out("\nExecution log\n")
    for event in report.events:
        out(f"  {event}\n")
    out("\nResults\n")
    for run in report.runs:
        detail = run.result.summary if run.result else (run.error or "")
        out(f"  {run.state.value:<9} {run.agent_id} (attempts {run.attempts}): {detail}\n")
        if show_deliverables and run.result:
            out(f"      {run.result.deliverable}\n")
    if report.files_changed:
        out("\nFiles changed (applied after approval)\n")
        for path in report.files_changed:
            out(f"  {path}\n")
    for test in report.test_runs:
        verdict = "PASSED" if test.passed else "FAILED"
        out(f"\nTest run: {test.command} -> {verdict} (exit {test.exit_code}, {test.seconds}s)\n")
    if report.criteria:
        out("\nAcceptance criteria\n")
        for criterion in report.criteria:
            mark = "UNMET" if criterion in report.unmet_criteria else "ok"
            out(f"  [{mark}] {criterion}\n")
    for item in report.escalations:
        out(f"  ESCALATION: {item}\n")
    for agent_id, action in report.pending_approvals:
        out(f"  NEEDS APPROVAL: {action} for {agent_id}\n")
    if report.paused:
        out(f"  PAUSED: {report.paused}\n")
    status = report_status(report)
    out(f"\n{status} - run {report.run_id} - tokens in/out: "
        f"{report.total_input_tokens}/{report.total_output_tokens}\n")
    if status in ("NEEDS_APPROVAL", "PAUSED"):
        out(f"Continue with: sati resume {report.run_id} [--approve ACTION ...] "
            "(plus the same --executor/--state-dir options)\n")


def _confirm_budget(orchestrator: MasterOrchestrator, estimated_tokens: int) -> bool:
    """Escalate before starting when the estimate alone exceeds the budget."""
    budget = orchestrator.resources.budget
    if estimated_tokens <= budget.total:
        return True
    gate = orchestrator._approval  # noqa: SLF001 - the CLI owns this orchestrator
    allowed, _ = gate.check("master-orchestrator", (SensitiveAction.BUDGET_OVERRUN,),
                            f"estimated {estimated_tokens:,} tokens exceeds the "
                            f"{budget.total:,}-token budget")
    return allowed


def _agent_command(args: argparse.Namespace, registry: AgentRegistry) -> int:
    payload = resolve_agent(registry, args.key, ResourceManager().router, Complexity.MEDIUM)
    if payload is None:
        sys.stderr.write(f"error: no registered agent clearly matches '{args.key}'\n")
        return EXIT_BAD_REQUEST
    if args.json:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        sys.stdout.write(f"{payload['agent_id']} ({payload['phase']}, {payload['model']}): "
                         f"{payload['system_prompt']}\n")
    return 0


def _audit_command(args: argparse.Namespace, registry: AgentRegistry) -> int:
    from sati.audit import AuditConfig, load_results, render_progress, run_audit, watch
    from sati.judge import ClaudeCodeJudge

    if args.watch:
        try:
            watch(registry, args.out, write=lambda text: (sys.stdout.write(text + "\n"),
                                                          sys.stdout.flush()))
        except KeyboardInterrupt:
            pass
        return 0
    if not args.status:
        sandbox = args.out.resolve()
        executor = ClaudeCodeExecutor(sandbox, timeout=args.agent_timeout, max_turns=6)
        try:
            judge = ClaudeCodeJudge() if args.judge else None
            run_audit(registry, executor, AuditConfig(sandbox, args.batch_size,
                                                      args.max_batches, args.concurrency,
                                                      frozenset(args.retest), args.stale,
                                                      frozenset(args.only), judge),
                      log=lambda line: sys.stdout.write(line + "\n"))
        except ValueError as exc:  # e.g. an unknown --retest agent id
            sys.stderr.write(f"error: {exc}\n")
            return 2
    sys.stdout.write(render_progress(registry, load_results(args.out)) + "\n")
    return 0


def _compare_command(args: argparse.Namespace, registry: AgentRegistry) -> int:
    import sati.compare as compare
    from sati.judge import ClaudeCodeJudge

    if not args.status:
        default = (compare.ACADEMIC_COMPARE_AGENTS if args.academic
                   else compare.COMPARE_AGENTS)
        agents = tuple(args.agents or (compare.benchmark_agents(registry, args.per_domain)
                                       if args.per_domain > 0 else default))
        unknown = [a for a in agents if a not in registry]
        if unknown:
            sys.stderr.write(f"error: unknown agent id(s): {', '.join(unknown)}\n")
            return 2
        sandbox = args.out.resolve()
        executor = ClaudeCodeExecutor(sandbox, timeout=args.agent_timeout, max_turns=6,
                                      web_agents=compare.COMPARE_WEB_AGENTS)
        compare.run_compare(registry, executor, ClaudeCodeJudge(), sandbox, agents, args.concurrency,
                    log=lambda line: (sys.stdout.write(line + "\n"), sys.stdout.flush()),
                    repeats=args.repeats)
    sys.stdout.write(compare.render_compare(compare.load_compare(args.out)))
    return 0


def _history_command(args: argparse.Namespace) -> int:
    rows = RunJournal(args.state_dir).history(args.limit)
    if args.routing:
        sys.stdout.write(render_routing(*routing_table(r for r in rows if r["finished"])))
        return 0
    if args.turns:
        sys.stdout.write(render_turns(turn_table(r for r in rows if r["finished"])))
        return 0
    if not rows:
        sys.stdout.write(f"no runs recorded in {args.state_dir}\n")
    for row in rows:
        sys.stdout.write(f"{row['run_id']}  {row.get('status', '?'):<14} "
                         f"{str(row.get('request', ''))[:70]}\n")
    return 0


def _lessons_command(args: argparse.Namespace) -> int:
    store = LessonStore(args.state_dir / LESSONS_FILE)
    for lesson in store.approved():
        when = f"/{lesson.pattern}/" if lesson.pattern else "up front"
        phases = f" [{', '.join(lesson.phases)}]" if lesson.phases else ""
        counts = store.stats.get(lesson.name)
        record = f" (shown in {counts['runs']} runs, {counts['succeeded']} succeeded)" \
            if counts else ""
        sys.stdout.write(f"active     {lesson.name}{phases}: {when} -> "
                         f"{lesson.advice[:80]}{record}\n")
    candidates = [e for e in store.entries if not (e.get("approved") and e.get("advice"))]
    for entry in sorted(candidates, key=lambda e: -int(e.get("seen", 0))):
        when = f"/{entry['pattern']}/" if entry["pattern"] else "up front"
        phases = f" [{', '.join(entry.get('phases') or ())}]" if entry.get("phases") else ""
        sys.stdout.write(f"candidate  {entry.get('name')}{phases}: {when} seen "
                         f"{entry.get('seen', 0)}x; example: {entry.get('example', '')}\n")
    sys.stdout.write(f"Edit {args.state_dir / LESSONS_FILE}: write 'advice' and set "
                     "'approved': true to activate a candidate.\n")
    return 0


def _use_utf8_output() -> None:
    """Agent output contains characters like '→'; Windows defaults redirected output
    to cp1252, which crashed runs while printing the report (audit finding)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _finish(args: argparse.Namespace, orchestrator: MasterOrchestrator,
            report: OrchestrationReport) -> int:
    _print_report(report, args.show_deliverables)
    metrics = build_metrics(report, orchestrator.services)
    if args.dashboard:
        sys.stdout.write("\n" + render(metrics) + "\n")
    if args.metrics_out:
        write_json(metrics, args.metrics_out)
        sys.stdout.write(f"metrics written to {args.metrics_out}\n")
    if args.summary_json:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        args.summary_json.write_text(json.dumps(report_summary(report), indent=2),
                                     encoding="utf-8")
    return EXIT_BY_STATUS[report_status(report)]


def _resume_command(args: argparse.Namespace, registry: AgentRegistry) -> int:
    try:
        orchestrator = _build(args, registry)
        approved = frozenset(SensitiveAction(a) for a in args.approve)
        report = orchestrator.resume(args.run_id, approved)
    except (AnalysisError, RoutingError, ExecutionError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_BAD_REQUEST
    return _finish(args, orchestrator, report)


def main(argv: list[str] | None = None) -> int:
    _use_utf8_output()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args = _parser().parse_args(argv)
    registry = AgentRegistry.default()
    if args.command == "agents":
        for spec in registry.all():
            sys.stdout.write(f"{spec.domain:<18} {spec.phase.name:<9} {spec.tier.value:<8} "
                             f"{spec.agent_id}\n")
        sys.stdout.write(f"\n{len(registry)} agents registered, all INACTIVE.\n")
        return 0
    if args.command == "agent":
        return _agent_command(args, registry)
    if args.command == "audit":
        return _audit_command(args, registry)
    if args.command == "compare":
        return _compare_command(args, registry)
    if args.command == "history":
        return _history_command(args)
    if args.command == "lessons":
        return _lessons_command(args)
    if args.command == "resume":
        return _resume_command(args, registry)
    if args.command == "install-command":
        try:
            paths = install_command(args.dest, force=args.force)
        except (FileExistsError, OSError) as exc:
            sys.stderr.write(f"error: {exc}\n")
            return EXIT_BAD_REQUEST
        sys.stdout.write("".join(f"installed {p}\n" for p in paths)
                         + "Use it in any Claude Code session: /sati <task>\n")
        return 0
    try:
        orchestrator = _build(args, registry)
        plan = orchestrator.plan(args.request)
        estimate = orchestrator.estimate(plan)
    except (AnalysisError, RoutingError, ExecutionError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_BAD_REQUEST
    if getattr(args, "json", False):
        shortlist = candidates(registry, args.request, args.candidates) if args.candidates else ()
        payload = plan_payload(registry, plan, estimate, orchestrator.resources.router,
                               candidates=shortlist,
                               facts=orchestrator.services.context.facts)
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return 0
    sys.stdout.write(format_plan(registry, plan) + "\n")
    sys.stdout.write(f"\nEstimate:      ~{estimate.tokens:,} tokens, ~${estimate.cost_usd:.4f} "
                     f"(budget {orchestrator.resources.budget.total:,})\n")
    for agent_id, (model, tokens) in estimate.per_agent.items():
        sys.stdout.write(f"  {agent_id:<36} {model:<20} ~{tokens:,}\n")
    if args.command == "plan":
        return 0
    if not _confirm_budget(orchestrator, estimate.tokens):
        sys.stderr.write("stopped: the estimated usage exceeds the budget and was not approved\n")
        return EXIT_BUDGET_DENIED
    report = orchestrator.execute(args.request, plan)
    return _finish(args, orchestrator, report)
