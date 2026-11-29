"""Agent lifecycle state machine. Transitions return new AgentRun objects."""

from __future__ import annotations

from dataclasses import replace

from sati.models import AgentRun, AgentState, ExecutionResult

S = AgentState

ALLOWED_TRANSITIONS: dict[AgentState, frozenset[AgentState]] = {
    S.INACTIVE: frozenset({S.SELECTED}),
    S.SELECTED: frozenset({S.QUEUED, S.STOPPED}),
    S.QUEUED: frozenset({S.ACTIVE, S.STOPPED}),
    S.ACTIVE: frozenset({S.REVIEW, S.FAILED, S.STOPPED}),
    S.REVIEW: frozenset({S.COMPLETED, S.FAILED, S.STOPPED}),
    # A failed task may be retried once the Master Agent re-queues it.
    S.FAILED: frozenset({S.QUEUED, S.STOPPED}),
    S.COMPLETED: frozenset(),
    S.STOPPED: frozenset(),
}

TERMINAL_STATES = frozenset({S.COMPLETED, S.STOPPED})


class IllegalTransitionError(RuntimeError):
    """Raised when a state change breaks the lifecycle rules."""


def transition(
    run: AgentRun,
    new_state: AgentState,
    *,
    result: ExecutionResult | None = None,
    error: str | None = None,
) -> AgentRun:
    """Return a copy of ``run`` in ``new_state``, or raise if not allowed."""
    if new_state not in ALLOWED_TRANSITIONS[run.state]:
        raise IllegalTransitionError(
            f"{run.agent_id}: {run.state.value} -> {new_state.value} is not allowed"
        )
    attempts = run.attempts + 1 if new_state == S.ACTIVE else run.attempts
    return replace(
        run,
        state=new_state,
        attempts=attempts,
        result=result if result is not None else run.result,
        error=error,
        history=run.history + (new_state,),
    )
