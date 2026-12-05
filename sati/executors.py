"""Executors perform one agent's task when the Master Agent hands it over.

An executor is stateless: it receives a fully prepared AgentTask and returns
an ExecutionResult. It cannot select, start or stop agents; it may only
*report* that more expertise is needed, which the Master Agent then decides on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from sati.models import AgentSpec, Complexity, ExecutionResult


# How a session that ran out of tool turns reports it (Claude Code result subtype).
TURN_LIMIT_MARKER = "error_max_turns"


class ExecutionError(RuntimeError):
    """An agent task failed. Carries tokens already spent so budgets stay accurate."""

    def __init__(self, message: str, *, input_tokens: int = 0, output_tokens: int = 0,
                 cache_read_tokens: int = 0, cache_write_tokens: int = 0, turns: int = 0):
        super().__init__(message)
        self.turns = turns
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cache_read_tokens = cache_read_tokens
        self.cache_write_tokens = cache_write_tokens


@dataclass(frozen=True)
class AgentTask:
    spec: AgentSpec
    request: str
    objective: str
    technologies: tuple[str, ...]
    upstream: tuple[tuple[str, str], ...]  # (agent name, digest) of relevant finished work
    model: str
    decisions: tuple[str, ...] = ()  # persistent project decision records
    files: tuple[tuple[str, str], ...] = ()  # (path, excerpt) retrieved on demand
    max_output_tokens: int = 32_000  # per-agent cap granted by the budget manager
    provider: str = "anthropic"
    # Added mid-run to a request that planned no code changes: may not edit files.
    read_only: bool = False
    criteria: tuple[str, ...] = ()  # acceptance criteria the verifier must check
    # Files the Master applied earlier in this run; given to VERIFY and RELEASE agents.
    changed_files: tuple[str, ...] = ()
    test_ownership: str = ""  # who writes the tests in this run, from this agent's view
    lessons: tuple[str, ...] = ()  # approved up-front lessons for this agent's phase
    # The analysed task complexity; executors may scale session effort with it.
    complexity: Complexity = Complexity.MEDIUM


class Executor(Protocol):
    name: str

    def execute(self, task: AgentTask) -> ExecutionResult: ...


class DryRunExecutor:
    """Simulates agents without calling any model. Useful for planning and tests.

    ``script`` lets callers override results per agent id, either with a fixed
    ExecutionResult or with a callable that may raise to simulate failure.
    """

    name = "dry-run"

    def __init__(
        self,
        script: dict[str, ExecutionResult | Callable[[AgentTask], ExecutionResult]] | None = None,
    ):
        self._script = dict(script or {})

    def execute(self, task: AgentTask) -> ExecutionResult:
        scripted = self._script.get(task.spec.agent_id)
        if callable(scripted):
            return scripted(task)
        if scripted is not None:
            return scripted
        upstream = ", ".join(name for name, _ in task.upstream) or "none"
        return ExecutionResult(
            summary=f"{task.spec.name} completed its part of: {task.objective}",
            deliverable=f"[dry-run] {task.spec.name} output (model {task.model}; "
                        f"built on: {upstream})",
        )
