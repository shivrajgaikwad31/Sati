"""Judge-model scoring of agent output (opt-in, round-3 item 7).

The audit's rule checks show that an agent ran and stayed on role. They say
little about quality. A judge model grades one output, or two outputs for the
same task blind, on three axes from 1 to 5:

- accuracy: claims about the given code are true; no invented defects
- usefulness: complete and actionable for the task as asked
- focus: does the task asked, concisely, without off-task content

The judge runs on a different model from the agents (Opus, not Sonnet) and
with no tools: everything it needs is in the prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from sati.claude_code import Runner, run_claude

JUDGE_MODEL = "claude-opus-5-5"
JUDGE_MAX_TURNS = 3
JUDGE_TIMEOUT_SECONDS = 600
AXES = ("accuracy", "usefulness", "focus")
MIN_SCORE, MAX_SCORE = 1, 5
PREFERENCES = ("first", "second", "tie")

RUBRIC = (
    "Score each axis from 1 (poor) to 5 (excellent). accuracy: every claim about the "
    "given code is true and no defect is invented; a wrong claim caps it at 2. "
    "For a manuscript task, an invented reference, DOI, number or quotation caps accuracy "
    "at 1. usefulness: complete and actionable for the task exactly as asked. focus: does the "
    "task asked, concisely, with nothing off-task. Judge the substance, not the length "
    "or the formatting. Give a reason under 60 words naming the deciding evidence."
)
SCORE_SYSTEM = ("You are a strict reviewer grading one AI agent's answer to a software task. "
                + RUBRIC)
COMPARE_SYSTEM = (
    "You are a strict reviewer grading two answers to the same software task, written "
    "by two different AI agents. You are not told who wrote which. Grade each on its "
    "own merits, then say which is better overall or 'tie'. Their order is random: do "
    "not favour the first or the second. " + RUBRIC)

_AXIS_SCHEMA = {"type": "integer", "minimum": MIN_SCORE, "maximum": MAX_SCORE}
_SCORE_PROPERTIES = {**{axis: _AXIS_SCHEMA for axis in AXES}, "reason": {"type": "string"}}
SCORE_SCHEMA: dict[str, Any] = {"type": "object", "properties": _SCORE_PROPERTIES,
                                "required": [*AXES, "reason"], "additionalProperties": False}
_SIDE_SCHEMA = {"type": "object", "properties": {axis: _AXIS_SCHEMA for axis in AXES},
                "required": list(AXES), "additionalProperties": False}
COMPARE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"first": _SIDE_SCHEMA, "second": _SIDE_SCHEMA,
                   "preferred": {"type": "string", "enum": list(PREFERENCES)},
                   "reason": {"type": "string"}},
    "required": ["first", "second", "preferred", "reason"], "additionalProperties": False,
}


@dataclass(frozen=True)
class Score:
    accuracy: int
    usefulness: int
    focus: int
    reason: str = ""
    tokens: int = 0  # judge tokens spent on this score (shared for a comparison)

    @property
    def mean(self) -> float:
        return (self.accuracy + self.usefulness + self.focus) / len(AXES)

    def as_dict(self) -> dict[str, Any]:
        return {"accuracy": self.accuracy, "usefulness": self.usefulness,
                "focus": self.focus, "mean": round(self.mean, 2), "reason": self.reason}


def _axis(data: dict[str, Any], axis: str) -> int:
    value = data[axis]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{axis} must be an integer, got {value!r}")
    if not MIN_SCORE <= value <= MAX_SCORE:
        raise ValueError(f"{axis} must be {MIN_SCORE}-{MAX_SCORE}, got {value}")
    return value


def parse_score(data: dict[str, Any], tokens: int = 0) -> Score:
    """A validated Score (raises KeyError or ValueError on bad judge output)."""
    return Score(*(_axis(data, axis) for axis in AXES), reason=str(data.get("reason", "")),
                 tokens=tokens)


class Judge(Protocol):
    def score(self, request: str, output: str) -> Score: ...

    def compare(self, request: str, first: str, second: str
                ) -> tuple[Score, Score, str, str]: ...


def _total(usage: dict[str, int]) -> int:
    return sum(usage.get(k, 0) for k in ("input_tokens", "output_tokens",
                                          "cache_read_tokens", "cache_write_tokens"))


class ClaudeCodeJudge:
    """Grades output in a tool-less Claude Code session on the Claude plan."""

    def __init__(self, *, model: str = JUDGE_MODEL, timeout: int = JUDGE_TIMEOUT_SECONDS,
                 runner: Runner | None = None):
        self._model = model
        self._timeout = timeout
        self._runner = runner

    def _ask(self, prompt: str, system: str, schema: dict[str, Any]
             ) -> tuple[dict[str, Any], int]:
        extra = {"runner": self._runner} if self._runner is not None else {}
        data, usage = run_claude(prompt, system=system, schema=schema, model=self._model,
                                 tools="", what="judge", max_turns=JUDGE_MAX_TURNS,
                                 timeout=self._timeout, **extra)
        return data, _total(usage)

    def score(self, request: str, output: str) -> Score:
        data, tokens = self._ask(f"TASK GIVEN TO THE AGENT:\n{request}\n\n"
                                 f"THE AGENT'S ANSWER:\n{output}", SCORE_SYSTEM, SCORE_SCHEMA)
        return parse_score(data, tokens)

    def compare(self, request: str, first: str, second: str
                ) -> tuple[Score, Score, str, str]:
        data, tokens = self._ask(f"TASK GIVEN TO BOTH AGENTS:\n{request}\n\n"
                                 f"FIRST ANSWER:\n{first}\n\nSECOND ANSWER:\n{second}",
                                 COMPARE_SYSTEM, COMPARE_SCHEMA)
        preferred = str(data["preferred"])
        if preferred not in PREFERENCES:
            raise ValueError(f"unknown preference {preferred!r}")
        reason = str(data.get("reason", ""))
        return (parse_score(data["first"], tokens), parse_score(data["second"]),
                preferred, reason)


def format_output(summary: str, deliverable: str, findings: tuple = ()) -> str:
    """The text a judge sees for one agent result."""
    parts = [f"Summary: {summary}", f"Deliverable:\n{deliverable}"]
    if findings:
        parts.append("Findings:\n" + "\n".join(f"- {f.describe()}" for f in findings))
    return "\n\n".join(parts)
