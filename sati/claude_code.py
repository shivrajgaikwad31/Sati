"""Claude Code backend: run Sati agents on your Claude plan, with no API key.

Each agent call is one non-interactive ``claude -p`` session that uses the
Claude Code sign-in already on this machine. API-key variables are removed from
the child environment, so usage always goes to the Claude plan, never to API
billing. ``--bare`` is deliberately not used: it only accepts API keys.

Sessions are started lean. They skip user settings, plugins, MCP servers, slash
commands and dynamic prompt sections, which measured about 9K instead of about
136K input tokens per call on this setup.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from sati import workspace as workspace_module

from sati.analyzer import AnalysisError
from sati.contract import (
    EXECUTOR_SCHEMA,
    analysis_schema,
    analyzer_system_prompt,
    parse_analysis,
    parse_result,
)
from sati.budget import SessionOverhead
from sati.executors import AgentTask, ExecutionError
from sati.models import EDIT_PHASES, Complexity, ExecutionResult, TaskAnalysis
from sati.prompts import agent_system_prompt, agent_user_prompt
from sati.registry import AgentRegistry

CLAUDE_BIN_ENV = "SATI_CLAUDE_BIN"
API_KEY_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
LEAN_FLAGS = ("--no-session-persistence", "--setting-sources", "project",
              "--strict-mcp-config", "--exclude-dynamic-system-prompt-sections",
              "--disable-slash-commands")
READ_ONLY_TOOLS = "Read,Grep,Glob"
EDIT_TOOLS = "Read,Grep,Glob,Edit,Write"
# Academic agents must check journal and reference facts against live sources. Only
# these two get the web, pre-approved: in -p mode an unapproved WebFetch is denied.
WEB_TOOLS = "WebSearch,WebFetch"
WEB_AGENTS = frozenset({"academic-researcher", "citation-verifier"})
WEB_MAX_TURNS = 20  # a fetch per reference or journal page needs more turns
ANALYZER_MODEL = "claude-opus-5-5"
DEFAULT_TIMEOUT_SECONDS = 900
DEFAULT_MAX_TURNS = 12
# Tool turns per session by task complexity. LOW keeps the flat limit every live run
# so far completed within; harder tasks read and edit more files, so they get more
# room instead of failing with error_max_turns. Tune once turn counts are measured.
MAX_TURNS_BY_COMPLEXITY = {Complexity.LOW: DEFAULT_MAX_TURNS, Complexity.MEDIUM: 16,
                           Complexity.HIGH: 24}
ANALYZER_MAX_TURNS = 4
STDERR_SNIPPET = 400

Runner = Callable[..., subprocess.CompletedProcess]


def find_claude() -> str:
    path = os.environ.get(CLAUDE_BIN_ENV) or shutil.which("claude")
    if not path:
        raise ExecutionError("Claude Code CLI not found: install Claude Code and sign in, "
                             f"or set {CLAUDE_BIN_ENV} to the claude executable")
    return path


def plan_environment() -> dict[str, str]:
    """The current environment minus API keys, so the Claude plan sign-in is used."""
    return {k: v for k, v in os.environ.items() if k not in API_KEY_VARIABLES}


def usage_from(data: dict[str, Any]) -> dict[str, int]:
    usage = data.get("usage") or {}
    return {"input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
            "cache_read_tokens": int(usage.get("cache_read_input_tokens") or 0),
            "cache_write_tokens": int(usage.get("cache_creation_input_tokens") or 0),
            "turns": int(data.get("num_turns") or 0)}


def run_claude(prompt: str, *, system: str, schema: dict[str, Any], model: str, tools: str,
               what: str, cwd: Path | None = None, max_turns: int = DEFAULT_MAX_TURNS,
               timeout: int = DEFAULT_TIMEOUT_SECONDS, permission_mode: str | None = None,
               allowed_tools: str = "",
               runner: Runner = subprocess.run) -> tuple[dict[str, Any], dict[str, int]]:
    """Run one plan-billed Claude Code session. Returns (structured output, usage)."""
    with tempfile.TemporaryDirectory(prefix="sati-") as tmp:
        system_file = Path(tmp, "system.txt")
        system_file.write_text(system, encoding="utf-8")
        cmd = [find_claude(), "-p", "--output-format", "json", "--model", model,
               "--system-prompt-file", str(system_file), "--json-schema", json.dumps(schema),
               "--tools", tools, "--max-turns", str(max_turns), *LEAN_FLAGS]
        if permission_mode:
            cmd += ["--permission-mode", permission_mode]
        if allowed_tools:
            cmd += ["--allowedTools", allowed_tools]
        try:
            proc = runner(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                          env=plan_environment(), cwd=str(cwd) if cwd else None, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise ExecutionError(f"{what}: Claude Code timed out after {timeout}s") from exc
        except OSError as exc:
            raise ExecutionError(f"{what}: could not start Claude Code ({exc})") from exc
    try:
        data = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        detail = (proc.stderr or proc.stdout or "").strip()[:STDERR_SNIPPET]
        raise ExecutionError(f"{what}: Claude Code exited {proc.returncode} without a "
                             f"result: {detail or 'no output'}") from exc
    usage = usage_from(data)
    if data.get("is_error") or data.get("subtype") != "success":
        reason = data.get("api_error_status") or data.get("subtype") or "error"
        detail = str(data.get("result") or "")[:STDERR_SNIPPET]
        raise ExecutionError(f"{what}: Claude Code reported {reason}: {detail}", **usage)
    structured = data.get("structured_output")
    if not isinstance(structured, dict):
        raise ExecutionError(f"{what}: Claude Code returned no structured output", **usage)
    return structured, usage


class ClaudeCodeExecutor:
    """Runs each agent as a lean Claude Code session on the Claude plan.

    Agents can read the project (Read, Grep, Glob). With ``allow_edits``,
    build/verify/release agents may also edit files, but only in an isolated
    copy: their changes are returned to the Master, which applies them after
    validation and approval. Nothing can run shell commands.
    """

    name = "claude-code"
    # Input a session adds beyond the prompt, cache included. Audit round 1 measured
    # ~4K for lean read-only sessions, but the live runs of 2026-12-04 measured ~16K
    # per read-only call and ~51K (median) per editing call, which reads, edits and
    # re-reads files over many tool turns. The estimate was 4.3x too low.
    read_only_overhead = SessionOverhead(cache_read=9_000, cache_write=3_000)
    edit_overhead = SessionOverhead(cache_read=33_000, cache_write=12_000)

    def __init__(self, project_root: Path | None = None, *, allow_edits: bool = False,
                 timeout: int = DEFAULT_TIMEOUT_SECONDS, max_turns: int | None = None,
                 web_agents: frozenset[str] = WEB_AGENTS, runner: Runner = subprocess.run):
        """``max_turns`` fixes the turn limit; by default it follows task complexity.
        ``web_agents`` get web search and fetch (a comparison adds its generic twin)."""
        self._root = project_root
        self._allow_edits = allow_edits
        self._timeout = timeout
        self._max_turns = max_turns
        self._web_agents = frozenset(web_agents)
        self._runner = runner

    @property
    def edits_enabled(self) -> bool:
        """True when build-like agents can change project files (the Master checks delivery)."""
        return self._allow_edits and self._root is not None

    def execute(self, task: AgentTask) -> ExecutionResult:
        spec = task.spec
        if task.provider != "anthropic":
            raise ExecutionError(f"{spec.agent_id}: Claude Code cannot run provider "
                                 f"'{task.provider}'")
        can_edit = self.edits_enabled and spec.phase in EDIT_PHASES and not task.read_only
        if not can_edit:
            return self._run(task, self._root, READ_ONLY_TOOLS, None)
        # Edits go to an isolated copy; the Master applies them after approval.
        with tempfile.TemporaryDirectory(prefix="sati-ws-") as tmp:
            # realpath expands Windows 8.3 short names (C:\Users\NAME~1): Claude Code
            # denies file access on short paths without manual approval (audit finding).
            workspace = Path(os.path.realpath(tmp), "project")
            workspace.mkdir()
            try:
                workspace_module.copy_project(self._root, workspace)
            except (OSError, shutil.Error) as exc:
                raise ExecutionError(f"could not copy the project for editing: {exc}") from exc
            before = workspace_module.snapshot(workspace)
            result = self._run(task, workspace, EDIT_TOOLS, "acceptEdits")
            found = workspace_module.diff(before, workspace)
            return replace(result, changes=found.changes, workspace_notes=found.notes)

    def _turns_for(self, task: AgentTask) -> int:
        if self._max_turns is not None:
            return self._max_turns
        turns = MAX_TURNS_BY_COMPLEXITY.get(task.complexity, DEFAULT_MAX_TURNS)
        return max(turns, WEB_MAX_TURNS) if task.spec.agent_id in self._web_agents else turns

    def _run(self, task: AgentTask, cwd: Path | None, tools: str,
             permission_mode: str | None) -> ExecutionResult:
        spec = task.spec
        web = spec.agent_id in self._web_agents
        data, usage = run_claude(
            agent_user_prompt(task), system=agent_system_prompt(spec), schema=EXECUTOR_SCHEMA,
            model=task.model, tools=f"{tools},{WEB_TOOLS}" if web else tools,
            what=spec.agent_id, cwd=cwd, max_turns=self._turns_for(task),
            timeout=self._timeout, permission_mode=permission_mode,
            allowed_tools=WEB_TOOLS if web else "", runner=self._runner)
        try:
            return parse_result(data, usage)
        except (KeyError, TypeError, ValueError) as exc:
            raise ExecutionError(f"{spec.agent_id}: output did not match the schema ({exc!r})",
                                 **usage) from exc


class ClaudeCodeAnalyzer:
    """Task analysis through Claude Code; may only pick registered agent ids."""

    name = "claude-code"

    def __init__(self, registry: AgentRegistry, *, timeout: int = DEFAULT_TIMEOUT_SECONDS,
                 runner: Runner = subprocess.run):
        self._registry = registry
        self._system = analyzer_system_prompt(registry)
        self._schema = analysis_schema(registry)
        self._timeout = timeout
        self._runner = runner

    def analyze(self, request: str) -> TaskAnalysis:
        if not request.strip():
            raise AnalysisError("request is empty")
        try:
            data, _ = run_claude(request, system=self._system, schema=self._schema,
                                 model=ANALYZER_MODEL, tools="", what="analysis",
                                 max_turns=ANALYZER_MAX_TURNS, timeout=self._timeout,
                                 runner=self._runner)
        except ExecutionError as exc:
            raise AnalysisError(str(exc)) from exc
        return parse_analysis(self._registry, request, data, self.name)
