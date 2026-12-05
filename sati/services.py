"""Bundle of platform-level optimisation services used by the Master Orchestrator."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sati.budget import HeuristicTokenCounter, TokenCounter
from sati.cache import ResultCache
from sati.communication import CommunicationOptimiser
from sati.context import ContextManager, FileIndex
from sati.execution import ExecutionController
from sati.journal import RunJournal
from sati.lessons import LessonStore
from sati.monitoring import UsageMonitor
from sati.resources import ResourceManager

CACHE_FILE = "cache.json"
KNOWLEDGE_FILE = "knowledge.json"
LESSONS_FILE = "lessons.json"


@dataclass
class PlatformServices:
    resources: ResourceManager
    context: ContextManager
    controller: ExecutionController
    monitor: UsageMonitor
    counter: TokenCounter
    cache: ResultCache | None = None
    project_root: Path | None = None  # where approved agent changes are applied
    test_command: str | None = None  # run by the Master after build/verify stages
    journal: RunJournal | None = None  # checkpoints and reports (needs a state dir)
    lessons: LessonStore = field(default_factory=LessonStore)  # remediation advice
    # Originals no agent may change (project-relative POSIX paths, files or folders),
    # e.g. the dissertation a manuscript is written from.
    sources: tuple[str, ...] = ()

    @classmethod
    def create(
        cls,
        resources: ResourceManager | None = None,
        *,
        project_root: Path | None = None,
        state_dir: Path | None = None,
        use_cache: bool = True,
        counter: TokenCounter | None = None,
        backoff_base: float | None = None,
        project: str = "default",
        test_command: str | None = None,
        sources: tuple[str, ...] = (),
    ) -> "PlatformServices":
        """Default wiring. ``state_dir`` persists cache and decision records."""
        resources = resources or ResourceManager()
        cache = None
        if use_cache:
            cache = ResultCache(state_dir / CACHE_FILE if state_dir else None)
        context = ContextManager(
            CommunicationOptimiser(),
            file_index=FileIndex(project_root) if project_root else None,
            knowledge_path=state_dir / KNOWLEDGE_FILE if state_dir else None,
        )
        controller_kwargs = {} if backoff_base is None else {"backoff_base": backoff_base}
        controller = ExecutionController(
            resources.max_concurrency, max_model_calls=resources.max_model_calls,
            **controller_kwargs)
        return cls(resources, context, controller, UsageMonitor(project),
                   counter or HeuristicTokenCounter(), cache,
                   project_root=project_root, test_command=test_command,
                   journal=RunJournal(state_dir) if state_dir else None,
                   lessons=LessonStore(state_dir / LESSONS_FILE if state_dir else None),
                   sources=tuple(sources))
