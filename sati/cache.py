"""Smart Caching System for agent results and task analyses.

A cache key hashes *everything* the output depends on: agent identity and
remit, prompt version, executor, model, request, objective, technologies and
the context fingerprint (upstream digests, decision records, file mtimes and
sizes). Any change produces a different key, so stale results are never
served. Entries also expire after a TTL. Only accepted (COMPLETED) results
are stored; cached results still go through validation and human approval.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from sati.intent import Intent
from sati.models import (Complexity, CriterionResult, ExecutionResult, Finding, Selection,
                         SensitiveAction, TaskAnalysis)

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 7 * 24 * 3600
CACHE_FORMAT = 1


def cache_key(**parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class CacheEntry:
    payload: dict[str, Any]
    created_at: float
    model: str
    tokens: int
    cost_usd: float


def result_to_dict(result: ExecutionResult) -> dict[str, Any]:
    data = asdict(result)
    data["sensitive_actions"] = [a.value for a in result.sensitive_actions]
    data["additional_expertise"] = list(result.additional_expertise)
    return data


def result_from_dict(data: dict[str, Any]) -> ExecutionResult:
    """Rebuild a cached result. Token fields are zero: a cache hit costs nothing."""
    return ExecutionResult(
        summary=data["summary"], deliverable=data["deliverable"], blocked=data["blocked"],
        sensitive_actions=tuple(SensitiveAction(a) for a in data["sensitive_actions"]),
        additional_expertise=tuple(data["additional_expertise"]), from_cache=True,
        # Entries written before round 3 lack these fields.
        handover=data.get("handover", ""),
        acceptance_criteria=tuple(data.get("acceptance_criteria", ())),
        criteria_results=tuple(CriterionResult(**r) for r in data.get("criteria_results", ())),
        findings=tuple(Finding(**f) for f in data.get("findings", ())),
    )


def analysis_to_dict(analysis: TaskAnalysis) -> dict[str, Any]:
    return {
        "objective": analysis.objective, "complexity": analysis.complexity.value,
        "technologies": list(analysis.technologies), "analyzer": analysis.analyzer,
        "notes": list(analysis.notes), "intent": analysis.intent.value,
        "selections": [[s.agent_id, s.reason] for s in analysis.selections],
    }


def analysis_from_dict(data: dict[str, Any]) -> TaskAnalysis:
    return TaskAnalysis(
        objective=data["objective"], complexity=Complexity(data["complexity"]),
        technologies=tuple(data["technologies"]),
        selections=tuple(Selection(a, r) for a, r in data["selections"]),
        analyzer=data["analyzer"], notes=tuple(data["notes"]) + ("served from cache",),
        intent=Intent(data.get("intent", Intent.CHANGE.value)),
    )


class ResultCache:
    def __init__(self, path: Path | None = None, ttl_seconds: int = DEFAULT_TTL_SECONDS,
                 clock: Callable[[], float] = time.time):
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds must be positive")
        self._path = path
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: dict[str, CacheEntry] = self._load()
        self.hits = 0
        self.misses = 0

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, key: str) -> CacheEntry | None:
        entry = self._entries.get(key)
        if entry is not None and self._clock() - entry.created_at > self._ttl:
            del self._entries[key]
            self._save()
            entry = None
        if entry is None:
            self.misses += 1
            return None
        self.hits += 1
        return entry

    def put(self, key: str, payload: dict[str, Any], *, model: str = "",
            tokens: int = 0, cost_usd: float = 0.0) -> None:
        self._entries[key] = CacheEntry(payload, self._clock(), model, tokens, cost_usd)
        self._save()

    def clear(self) -> None:
        self._entries.clear()
        self._save()

    @property
    def hit_rate(self) -> float:
        lookups = self.hits + self.misses
        return self.hits / lookups if lookups else 0.0

    # --------------------------------------------------------- persistence
    def _load(self) -> dict[str, CacheEntry]:
        if self._path is None or not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if raw.get("format") != CACHE_FORMAT:
                logger.warning("cache %s has an old format; starting empty", self._path)
                return {}
            return {k: CacheEntry(**v) for k, v in raw["entries"].items()}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("ignoring unreadable cache %s: %s", self._path, exc)
            return {}

    def _save(self) -> None:
        if self._path is None:
            return
        data = {"format": CACHE_FORMAT,
                "entries": {k: asdict(v) for k, v in self._entries.items()}}
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(self._path)
        except OSError as exc:
            logger.warning("could not save cache %s: %s", self._path, exc)
