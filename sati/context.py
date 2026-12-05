"""Intelligent Context Manager.

Each agent gets only what is relevant to it:

* digests of finished work from the phases it depends on (or its own domain),
* persistent project decision records from earlier runs (separate from task context),
* excerpts of project files matching the request, for coding and verification work.

Every context has a fingerprint (content plus file mtimes/sizes) that feeds the
result cache, so a change to any input invalidates cached results automatically.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from sati.communication import CommunicationOptimiser
from sati.models import AgentSpec, ExecutionResult, Phase

logger = logging.getLogger(__name__)
P = Phase

RELEVANT_PHASES: dict[Phase, frozenset[Phase]] = {
    P.DISCOVERY: frozenset({P.DISCOVERY}),
    P.DESIGN: frozenset({P.DISCOVERY, P.DESIGN}),
    P.BUILD: frozenset({P.DISCOVERY, P.DESIGN, P.BUILD}),
    P.VERIFY: frozenset({P.DESIGN, P.BUILD, P.VERIFY}),
    P.RELEASE: frozenset({P.BUILD, P.VERIFY, P.RELEASE}),
}
FILE_CONTEXT_PHASES = frozenset({P.BUILD, P.VERIFY})
# Academic assessments (contribution, journal checklist) carry over to the next run.
DECISION_DOMAINS = frozenset({"architecture", "academic"})
DEFAULT_MAX_ITEMS = 8
DEFAULT_MAX_DECISIONS = 10

SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", ".sati",
                       "dist", "build", ".mypy_cache", ".pytest_cache", ".idea", ".vscode"})
TEXT_SUFFIXES = frozenset(".py .ts .tsx .js .jsx .json .md .toml .yaml .yml .cfg .ini .sql "
                          ".html .css .go .rs .java .kt .rb .php .cs .vue .svelte "
                          ".tex .bib .txt .rst".split())
MAX_FILE_BYTES = 200_000
MAX_SCANNED_FILES = 5_000
SNIPPET_CHARS = 1_500
SNIPPET_LINES_BEFORE = 10
MAX_FILES = 3
MIN_TOKEN_LEN = 4


@dataclass(frozen=True)
class AgentContext:
    upstream: tuple[tuple[str, str], ...]
    decisions: tuple[str, ...]
    files: tuple[tuple[str, str], ...]
    fingerprint: str


def _hash(payload: object) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class FileIndex:
    """On-demand retrieval of the few project files that match a request."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self._content: dict[str, tuple[int, int, str]] = {}  # path -> (mtime_ns, size, text)

    def _files(self):
        scanned = 0
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                path = Path(dirpath, name)
                if path.suffix.lower() not in TEXT_SUFFIXES:
                    continue
                scanned += 1
                if scanned > MAX_SCANNED_FILES:
                    logger.warning("file index stopped after %d files", MAX_SCANNED_FILES)
                    return
                yield path

    def _read(self, path: Path) -> tuple[str, str] | None:
        """Return (text, fingerprint); re-reads only when mtime or size changed."""
        try:
            stat = path.stat()
        except OSError:
            return None
        if stat.st_size > MAX_FILE_BYTES:
            return None
        key = str(path)
        cached = self._content.get(key)
        if cached is None or cached[:2] != (stat.st_mtime_ns, stat.st_size):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                logger.warning("cannot read %s: %s", path, exc)
                return None
            self._content[key] = (stat.st_mtime_ns, stat.st_size, text)
        mtime, size, text = self._content[key]
        return text, f"{mtime}:{size}"

    def relevant(self, tokens: frozenset[str], limit: int = MAX_FILES
                 ) -> tuple[tuple[str, str, str], ...]:
        """Top files by keyword hits: (relative path, excerpt, fingerprint)."""
        terms = {t for t in tokens if len(t) >= MIN_TOKEN_LEN and "-" not in t}
        if not terms:
            return ()
        scored = []
        for path in self._files():
            read = self._read(path)
            if read is None:
                continue
            text, fingerprint = read
            rel = path.relative_to(self.root).as_posix()
            lowered = text.lower()
            score = sum(3 for t in terms if t in rel.lower()) + sum(1 for t in terms if t in lowered)
            if score:
                scored.append((score, rel, text, fingerprint, terms))
        scored.sort(key=lambda s: (-s[0], s[1]))
        return tuple((rel, self._excerpt(text, terms), fp)
                     for _, rel, text, fp, terms in scored[:limit])

    @staticmethod
    def _excerpt(text: str, terms: set[str]) -> str:
        lines = text.splitlines()
        first = next((i for i, line in enumerate(lines)
                      if any(t in line.lower() for t in terms)), 0)
        start = max(0, first - SNIPPET_LINES_BEFORE)
        return "\n".join(lines[start:])[:SNIPPET_CHARS]


class ContextManager:
    def __init__(
        self,
        comms: CommunicationOptimiser | None = None,
        *,
        relevance_filter: bool = True,
        max_items: int = DEFAULT_MAX_ITEMS,
        file_index: FileIndex | None = None,
        knowledge_path: Path | None = None,
        max_decisions: int = DEFAULT_MAX_DECISIONS,
    ):
        self.comms = comms or CommunicationOptimiser()
        self.relevance_filter = relevance_filter
        self.max_items = max_items
        self.file_index = file_index
        self._knowledge_path = knowledge_path
        self._max_decisions = max_decisions
        data = self._load()
        self._decisions: list[str] = [str(d) for d in data.get("decisions", [])
                                      ][-self._max_decisions:]
        # Round-3: facts agents used to rediscover every run (test command, runtime).
        self._facts: dict[str, str] = {str(k): str(v) for k, v in
                                       dict(data.get("facts", {})).items()}
        self._snapshot = self._visible()  # what this run's agents see

    # ----------------------------------------------- persistent knowledge
    def _load(self) -> dict:
        if self._knowledge_path is None or not self._knowledge_path.exists():
            return {}
        try:
            data = json.loads(self._knowledge_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            return data
        except (OSError, ValueError) as exc:
            logger.warning("ignoring unreadable project knowledge %s: %s",
                           self._knowledge_path, exc)
            return {}

    def _save(self) -> None:
        if self._knowledge_path is None:
            return
        try:
            self._knowledge_path.parent.mkdir(parents=True, exist_ok=True)
            self._knowledge_path.write_text(
                json.dumps({"decisions": self._decisions, "facts": self._facts}, indent=2),
                encoding="utf-8")
        except OSError as exc:
            logger.warning("could not save project knowledge: %s", exc)

    def _visible(self) -> tuple[str, ...]:
        facts = tuple(f"Project fact - {k}: {v}" for k, v in sorted(self._facts.items()))
        return facts + tuple(self._decisions)

    @property
    def decisions(self) -> tuple[str, ...]:
        return tuple(self._decisions)

    @property
    def facts(self) -> dict[str, str]:
        return dict(self._facts)

    def remember_fact(self, key: str, value: str) -> None:
        """Record a verified project fact (e.g. a test command that ran) for later runs."""
        if self._facts.get(key) == value:
            return
        self._facts = {**self._facts, key: value}
        self._save()

    def begin_run(self) -> None:
        """Freeze the decisions this run's agents see, including earlier runs."""
        self._snapshot = self._visible()

    def remember(self, spec: AgentSpec, result: ExecutionResult) -> None:
        """Record design decisions for future runs (not resent within this run)."""
        if spec.domain not in DECISION_DOMAINS and spec.agent_id != "architecture-decision-recorder":
            return
        record = f"{spec.name}: {self.comms.digest(result.summary)}"
        if record in self._decisions:
            return
        self._decisions = (self._decisions + [record])[-self._max_decisions:]
        self._save()

    # ------------------------------------------------------- task context
    def build(
        self,
        spec: AgentSpec,
        request_tokens: frozenset[str],
        completed: list[tuple[AgentSpec, ExecutionResult]],
    ) -> AgentContext:
        # Round-3: the structured handover (decisions, interfaces, files) is what the
        # next specialist needs; the summary is only a fallback for older results.
        relevant = [
            (s.name, r.handover or r.summary) for s, r in completed
            if not self.relevance_filter
            or s.phase in RELEVANT_PHASES[spec.phase] or s.domain == spec.domain
        ]
        upstream = self.comms.condense(relevant)[-self.max_items:]
        files: tuple[tuple[str, str, str], ...] = ()
        if self.file_index is not None and spec.phase in FILE_CONTEXT_PHASES:
            files = self.file_index.relevant(request_tokens)
        fingerprint = _hash({
            "upstream": upstream, "decisions": self._snapshot,
            "files": [(path, fp) for path, _, fp in files],
        })
        return AgentContext(
            upstream=upstream,
            decisions=self._snapshot,
            files=tuple((path, excerpt) for path, excerpt, _ in files),
            fingerprint=fingerprint,
        )
