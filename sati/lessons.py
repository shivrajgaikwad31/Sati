"""Lessons learned from failed test runs, given to the agent that repairs them.

Round-3 review: every remediation hint so far was hand-coded into the
orchestrator after an audit. Agents cannot rewrite their own instructions, so
learning happens through this curated store instead:

* Built-in lessons (the two hints proven in round 2) always apply.
* When tests stay red after every remediation round, the Master records the
  error types it saw as *candidate* lessons in ``<state-dir>/lessons.json``.
* A human reviews a candidate, writes its advice and sets ``"approved": true``.
  Only approved lessons are ever shown to agents, so a wrong guess cannot
  spread on its own.

File format::

    {"lessons": [{"name": "exc-permissionerror", "pattern": "PermissionError",
                  "advice": "", "approved": false, "seen": 1,
                  "example": "PermissionError: ...", "first_seen": "2026-12-01"}]}
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)

EXCEPTION_NAME = re.compile(r"\b([A-Z]\w*(?:Error|Exception))\b")
MAX_CANDIDATES_PER_RUN = 3
EXAMPLE_CHARS = 300


@dataclass(frozen=True)
class Lesson:
    name: str
    pattern: str
    advice: str

    def matches(self, text: str) -> bool:
        try:
            return re.search(self.pattern, text, re.IGNORECASE) is not None
        except re.error:
            logger.warning("lesson %s has an invalid pattern; ignored", self.name)
            return False


BUILTIN_LESSONS: tuple[Lesson, ...] = (
    # wf2 live rerun: a known-defect test passed once another agent fixed the defect.
    Lesson("unexpected-success", r"unexpected success|xpass",
           "An unexpected success means a known defect is now fixed: remove its "
           "expected-failure marker (unittest expectedFailure, pytest xfail) instead of "
           "changing the code."),
    # wf2 live rerun 2: the resolver treated an open SQLite connection as a temp-dir bug.
    Lesson("locked-file", r"WinError 32|being used by another process|database is locked",
           "A file is still open when it is deleted (Windows locks open files): find the "
           "connection or handle that is still open and close it, e.g. with a context "
           "manager or in teardown."),
)


class LessonStore:
    def __init__(self, path: Path | None = None):
        self._path = path
        self._entries: list[dict] = self._load()

    def _load(self) -> list[dict]:
        if self._path is None or not self._path.exists():
            return []
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return [e for e in data.get("lessons", []) if isinstance(e, dict) and "pattern" in e]
        except (OSError, ValueError, AttributeError) as exc:
            logger.warning("ignoring unreadable lessons file %s: %s", self._path, exc)
            return []

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps({"lessons": self._entries}, indent=2),
                                  encoding="utf-8")
        except OSError as exc:
            logger.warning("could not save lessons: %s", exc)

    @property
    def entries(self) -> tuple[dict, ...]:
        return tuple(self._entries)

    def approved(self) -> tuple[Lesson, ...]:
        learned = tuple(Lesson(str(e.get("name", e["pattern"])), str(e["pattern"]),
                               str(e.get("advice", "")))
                        for e in self._entries if e.get("approved") and e.get("advice"))
        return BUILTIN_LESSONS + learned

    def matching(self, text: str) -> tuple[Lesson, ...]:
        return tuple(lesson for lesson in self.approved() if lesson.matches(text))

    def propose(self, failure_output: str) -> list[str]:
        """Record unexplained error types as candidates for a human to review."""
        if self.matching(failure_output):
            return []  # an approved lesson already covers this failure
        names = list(dict.fromkeys(EXCEPTION_NAME.findall(failure_output)))
        added: list[str] = []
        for exc_name in names[:MAX_CANDIDATES_PER_RUN]:
            pattern = re.escape(exc_name)
            entry = next((e for e in self._entries if e["pattern"] == pattern), None)
            if entry is None:
                line = next((ln for ln in failure_output.splitlines() if exc_name in ln), "")
                entry = {"name": f"exc-{exc_name.lower()}", "pattern": pattern, "advice": "",
                         "approved": False, "seen": 0, "example": line[:EXAMPLE_CHARS],
                         "first_seen": date.today().isoformat()}
                self._entries.append(entry)
                added.append(entry["name"])
            entry["seen"] = int(entry.get("seen", 0)) + 1
        if names:
            self._save()
        return added
