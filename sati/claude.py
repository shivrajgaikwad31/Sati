"""Claude-backed analyzer and executor (Anthropic Python SDK).

Credentials come from the environment (ANTHROPIC_API_KEY, or an
``ant auth login`` profile). Nothing here is hardcoded.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import anthropic

from sati.analyzer import AnalysisError
from sati.budget import HeuristicTokenCounter
from sati.contract import (
    EXECUTOR_SCHEMA,
    analysis_schema,
    analyzer_system_prompt,
    parse_analysis,
    parse_result,
)
from sati.executors import AgentTask, ExecutionError
from sati.models import ExecutionResult, ModelTier, TaskAnalysis
from sati.prompts import agent_system_prompt, agent_user_prompt
from sati.registry import AgentRegistry

logger = logging.getLogger(__name__)

ANALYZER_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Haiku has no server-side refusal fallback; the others route by refusal category.
MODELS_WITH_FALLBACK = frozenset({"claude-opus-5-5", "claude-sonnet-5-5"})
EFFORT_BY_TIER = {ModelTier.DEEP: "high", ModelTier.STANDARD: "medium", ModelTier.LIGHT: "low"}
ANALYZER_MAX_TOKENS = 16_000


def _request_kwargs(model: str, effort: str, schema: dict[str, Any]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": model,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    }
    if model in MODELS_WITH_FALLBACK:
        kwargs["extra_headers"] = {"anthropic-beta": FALLBACK_BETA}
        kwargs["extra_body"] = {"fallbacks": "default"}
    return kwargs


def _usage(message: Any) -> dict[str, int]:
    """Exact token counts from the response, including prompt-cache reads/writes."""
    usage = getattr(message, "usage", None)
    return {"input_tokens": getattr(usage, "input_tokens", 0) or 0,
            "output_tokens": getattr(usage, "output_tokens", 0) or 0,
            "cache_read_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            "cache_write_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0}


def _json_from(message: Any, what: str) -> dict[str, Any]:
    spent = _usage(message)  # cache tokens kept separate so failures are priced right
    if message.stop_reason == "refusal":
        raise ExecutionError(f"{what}: Claude declined the request", **spent)
    if message.stop_reason == "max_tokens":
        raise ExecutionError(f"{what}: response was cut off at max_tokens", **spent)
    text = next((b.text for b in message.content if b.type == "text"), None)
    if text is None:
        raise ExecutionError(f"{what}: response had no text block", **spent)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExecutionError(f"{what}: invalid JSON in response ({exc})", **spent) from exc
    if not isinstance(data, dict):
        raise ExecutionError(f"{what}: expected a JSON object", **spent)
    return data


def _describe_api_error(exc: anthropic.APIError) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return "authentication failed - set ANTHROPIC_API_KEY or run `ant auth login`"
    if isinstance(exc, anthropic.RateLimitError):
        return "rate limited by the Claude API"
    if isinstance(exc, anthropic.APIStatusError):
        return f"Claude API error {exc.status_code}: {exc.message}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "could not reach the Claude API"
    return f"Claude API error: {exc}"


class ClaudeAnalyzer:
    """Claude chooses agents; it can only pick ids that exist in the registry."""

    name = "claude"

    def __init__(self, registry: AgentRegistry, client: anthropic.Anthropic | None = None):
        self._registry = registry
        self._client = client or anthropic.Anthropic()
        self._system = analyzer_system_prompt(registry)
        self._schema = analysis_schema(registry)

    def analyze(self, request: str) -> TaskAnalysis:
        if not request.strip():
            raise AnalysisError("request is empty")
        system = self._system
        try:
            message = self._client.messages.create(
                max_tokens=ANALYZER_MAX_TOKENS,
                # The 156-agent catalog is identical on every call: cache the prefix.
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": request}],
                **_request_kwargs(ANALYZER_MODEL, "high", self._schema),
            )
            data = _json_from(message, "analysis")
        except anthropic.APIError as exc:
            raise AnalysisError(_describe_api_error(exc)) from exc
        except ExecutionError as exc:
            raise AnalysisError(str(exc)) from exc

        return parse_analysis(self._registry, request, data, self.name)


class ClaudeExecutor:
    name = "claude"

    def __init__(self, client: anthropic.Anthropic | None = None):
        self._client = client or anthropic.Anthropic()

    def execute(self, task: AgentTask) -> ExecutionResult:
        spec = task.spec
        if task.provider != "anthropic":
            raise ExecutionError(f"{spec.agent_id}: ClaudeExecutor cannot run provider "
                                 f"'{task.provider}'")
        try:
            with self._client.messages.stream(
                max_tokens=task.max_output_tokens,  # cap granted by the budget manager
                system=agent_system_prompt(spec),
                messages=[{"role": "user", "content": agent_user_prompt(task)}],
                **_request_kwargs(task.model, EFFORT_BY_TIER[spec.tier], EXECUTOR_SCHEMA),
            ) as stream:
                message = stream.get_final_message()
        except anthropic.APIError as exc:
            raise ExecutionError(_describe_api_error(exc)) from exc

        data = _json_from(message, spec.agent_id)
        try:
            return self._result_from(data, message)
        except (KeyError, TypeError, ValueError) as exc:
            raise ExecutionError(f"{spec.agent_id}: output did not match the schema ({exc!r})",
                                 **_usage(message)) from exc

    @staticmethod
    def _result_from(data: dict[str, Any], message: Any) -> ExecutionResult:
        return parse_result(data, _usage(message))


def available_models(client: anthropic.Anthropic, models: tuple[str, ...]) -> set[str]:
    """Ask the provider which configured models this account can actually use."""
    found = set()
    for model in models:
        try:
            client.models.retrieve(model)
            found.add(model)
        except anthropic.NotFoundError:
            logger.warning("model %s is not available to this account", model)
        except anthropic.APIError as exc:
            raise ExecutionError(_describe_api_error(exc)) from exc
    return found


class ClaudeTokenCounter:
    """Exact input-token counts from the provider's count_tokens endpoint."""

    name = "claude"

    def __init__(self, client: anthropic.Anthropic | None = None):
        self._client = client or anthropic.Anthropic()
        self._fallback = HeuristicTokenCounter()

    def count(self, system: str, prompt: str, model: str) -> int:
        try:
            return self._client.messages.count_tokens(
                model=model, system=system,
                messages=[{"role": "user", "content": prompt}]).input_tokens
        except anthropic.APIError as exc:
            logger.warning("count_tokens failed (%s); using heuristic estimate",
                           _describe_api_error(exc))
            return self._fallback.count(system, prompt, model)
