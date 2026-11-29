"""Command line entry point.

    python -m sati plan "Add Google login to my React + FastAPI app"
    python -m sati run  "..." --executor dry-run --dashboard
    python -m sati run  "..." --executor claude --analyzer claude --state-dir .sati
    python -m sati agents
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from sati.analyzer import AnalysisError, HeuristicAnalyzer
from sati.approval import ApprovalGate, ConsoleApprover, DenyAllApprover
from sati.budget import DEFAULT_RESERVE_RATIO
from sati.claude_code import DEFAULT_TIMEOUT_SECONDS, ClaudeCodeAnalyzer, ClaudeCodeExecutor
from sati.dashboard import build_metrics, render, write_json
from sati.executors import DryRunExecutor, ExecutionError
from sati.integration import DEFAULT_COMMAND_PATH, install_command, plan_payload, resolve_agent
from sati.models import Complexity, OperatingMode, OrchestrationReport, SensitiveAction
from sati.orchestrator import MasterOrchestrator
from sati.planner import format_plan
from sati.registry import AgentRegistry
from sati.resources import DEFAULT_MAX_CONCURRENCY, DEFAULT_TOKEN_BUDGET, ResourceManager
from sati.routing import RoutingError
from sati.services import PlatformServices

EXIT_INCOMPLETE, EXIT_BAD_REQUEST, EXIT_BUDGET_DENIED = 1, 2, 3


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
    audit.add_argument("--status", action="store_true", help="show progress only")
    audit.add_argument("--watch", action="store_true", help="live progress bars until done")
    install = sub.add_parser("install-command",
                             help="install the global /sati command for Claude Code")
    install.add_argument("--dest", type=Path, default=DEFAULT_COMMAND_PATH)
    install.add_argument("--force", action="store_true")
    for name in ("plan", "run"):
        cmd = sub.add_parser(name, help=f"{name} a request")
        cmd.add_argument("request")
        cmd.add_argument("--analyzer", choices=["heuristic", "claude", "claude-code"],
                         default="heuristic",
                         help="claude-code uses your Claude plan; claude needs an API key")
        cmd.add_argument("--max-concurrency", type=int, default=DEFAULT_MAX_CONCURRENCY)
        cmd.add_argument("--token-budget", type=int, default=DEFAULT_TOKEN_BUDGET)
        cmd.add_argument("--reserve-ratio", type=float, default=DEFAULT_RESERVE_RATIO,
                         help="share of the budget protected for testing/security/review")
        cmd.add_argument("--state-dir", type=Path,
                         help="persist the result cache and decision records here")
        cmd.add_argument("--no-cache", action="store_true")
    sub.choices["plan"].add_argument("--json", action="store_true",
                                     help="machine-readable plan for Claude Code")
    run = sub.choices["run"]
    run.add_argument("--executor", choices=["dry-run", "claude-code", "claude"],
                     default="dry-run",
                     help="claude-code runs agents on your Claude plan; claude needs an API key")
    run.add_argument("--allow-edits", action="store_true",
                     help="claude-code: let build/verify/release agents edit project files")
    run.add_argument("--agent-timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS,
                     help="claude-code: seconds per agent session")
    run.add_argument("--mode", choices=[m.value for m in OperatingMode],
                     default=OperatingMode.REVIEW.value)
    run.add_argument("--non-interactive", action="store_true",
                     help="deny every sensitive action instead of prompting")
    run.add_argument("--spend-limit", type=float, help="USD; exceeding it needs approval")
    run.add_argument("--max-model-calls", type=int)
    run.add_argument("--project-root", type=Path,
                     help="project to work on (default: current directory for claude-code)")
    run.add_argument("--test-command",
                     help='test command the Master runs after build/verify stages, '
                          'e.g. "python -m pytest -q"')
    run.add_argument("--exact-token-count", action="store_true",
                     help="estimate with the provider's count_tokens endpoint")
    run.add_argument("--dashboard", action="store_true", help="print the optimisation dashboard")
    run.add_argument("--metrics-out", type=Path, help="write metrics and audit log as JSON")
    run.add_argument("--show-deliverables", action="store_true")
    return parser


def _build(args: argparse.Namespace, registry: AgentRegistry) -> MasterOrchestrator:
    heuristic = HeuristicAnalyzer(registry)
    analyzer, executor, counter = heuristic, DryRunExecutor(), None
    executor_name = getattr(args, "executor", "dry-run")
    project_root = getattr(args, "project_root", None)
    if project_root is None and executor_name == "claude-code":
        project_root = Path.cwd()  # same root for agent workspaces and applied changes
    resources = ResourceManager(
        max_concurrency=args.max_concurrency, token_budget=args.token_budget,
        reserve_ratio=args.reserve_ratio, spend_limit_usd=getattr(args, "spend_limit", None),
        max_model_calls=getattr(args, "max_model_calls", None))
    if args.analyzer == "claude-code" or executor_name == "claude-code":
        if getattr(args, "exact_token_count", False):
            raise ValueError("--exact-token-count needs an API key; it is not available "
                             "with the claude-code backend")
        timeout = getattr(args, "agent_timeout", DEFAULT_TIMEOUT_SECONDS)
        if args.analyzer == "claude-code":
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
        if args.analyzer == "claude":
            analyzer = ClaudeAnalyzer(registry, client=client)
        if executor_name == "claude":
            executor = ClaudeExecutor(client=client)
        if getattr(args, "exact_token_count", False):
            counter = ClaudeTokenCounter(client)
    services = PlatformServices.create(
        resources, project_root=project_root.resolve() if project_root else None,
        state_dir=args.state_dir, use_cache=not args.no_cache, counter=counter,
        backoff_base=0.0 if executor_name == "dry-run" else None,
        project=(project_root or Path.cwd()).resolve().name,
        test_command=getattr(args, "test_command", None))
    mode = OperatingMode(getattr(args, "mode", OperatingMode.REVIEW.value))
    approver = DenyAllApprover() if getattr(args, "non_interactive", False) else ConsoleApprover()
    return MasterOrchestrator(registry, analyzer, executor, ApprovalGate(mode, approver),
                              fallback_analyzer=heuristic, services=services)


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
    for item in report.escalations:
        out(f"  ESCALATION: {item}\n")
    status = "SUCCESS" if report.succeeded else "INCOMPLETE"
    out(f"\n{status} - tokens in/out: {report.total_input_tokens}/{report.total_output_tokens}\n")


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
            run_audit(registry, executor, AuditConfig(sandbox, args.batch_size,
                                                      args.max_batches, args.concurrency,
                                                      frozenset(args.retest)),
                      log=lambda line: sys.stdout.write(line + "\n"))
        except ValueError as exc:  # e.g. an unknown --retest agent id
            sys.stderr.write(f"error: {exc}\n")
            return 2
    sys.stdout.write(render_progress(registry, load_results(args.out)) + "\n")
    return 0


def _use_utf8_output() -> None:
    """Agent output contains characters like '→'; Windows defaults redirected output
    to cp1252, which crashed runs while printing the report (audit finding)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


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
        payload = plan_payload(registry, plan, estimate, orchestrator.resources.router)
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
    _print_report(report, args.show_deliverables)
    metrics = build_metrics(report, orchestrator.services)
    if args.dashboard:
        sys.stdout.write("\n" + render(metrics) + "\n")
    if args.metrics_out:
        write_json(metrics, args.metrics_out)
        sys.stdout.write(f"metrics written to {args.metrics_out}\n")
    return 0 if report.succeeded else EXIT_INCOMPLETE
