"""Run journal: checkpoints, event log and final reports under ``<state-dir>/runs``.

Every run gets a directory ``runs/<run_id>/`` with

* ``checkpoint.json`` - the full session after each finished agent and stage
  (see ``sati.session``), used by ``sati resume <run_id>``;
* ``events.jsonl``    - one line per lifecycle event, for audits;
* ``report.json``     - the final outcome and metrics, used by ``sati history``.
"""

from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

RUNS_DIR = "runs"
CHECKPOINT = "checkpoint.json"
EVENTS = "events.jsonl"
REPORT = "report.json"


def new_run_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{secrets.token_hex(2)}"


class RunJournal:
    def __init__(self, state_dir: Path):
        self.root = state_dir / RUNS_DIR
        ignore = state_dir / ".gitignore"
        if not ignore.exists():  # local run state never belongs in the project's history
            try:
                state_dir.mkdir(parents=True, exist_ok=True)
                ignore.write_text("*\n", encoding="utf-8")
            except OSError as exc:
                logger.warning("could not write %s: %s", ignore, exc)

    def _dir(self, run_id: str) -> Path:
        if not run_id or any(c in run_id for c in "/\\:") or run_id in (".", ".."):
            raise ValueError(f"invalid run id: {run_id!r}")
        return self.root / run_id

    def _write(self, path: Path, data: Any) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
            tmp.replace(path)  # atomic: a crash never leaves a half-written checkpoint
        except OSError as exc:
            logger.warning("could not write %s: %s", path, exc)

    def checkpoint(self, run_id: str, data: dict[str, Any]) -> None:
        self._write(self._dir(run_id) / CHECKPOINT, data)

    def event(self, run_id: str, event: str) -> None:
        path = self._dir(run_id) / EVENTS
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"t": datetime.now().isoformat(timespec="seconds"),
                                         "event": event}) + "\n")
        except OSError as exc:
            logger.warning("could not append to %s: %s", path, exc)

    def report(self, run_id: str, data: dict[str, Any]) -> None:
        self._write(self._dir(run_id) / REPORT, data)

    def load_checkpoint(self, run_id: str) -> dict[str, Any]:
        path = self._dir(run_id) / CHECKPOINT
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError(f"no checkpoint for run {run_id} in {self.root}") from None
        except (OSError, ValueError) as exc:
            raise ValueError(f"unreadable checkpoint for run {run_id}: {exc}") from exc

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        """Most recent runs first: the final report, or the checkpoint if unfinished."""
        if not self.root.exists():
            return []
        rows = []
        for run_dir in sorted(self.root.iterdir(), reverse=True):
            for name, finished in ((REPORT, True), (CHECKPOINT, False)):
                path = run_dir / name
                if path.exists():
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    rows.append({"run_id": run_dir.name, "finished": finished, **(
                        data if finished else {"request": data.get("request", ""),
                                               "status": "UNFINISHED"})})
                    break
            if len(rows) >= limit:
                break
        return rows
