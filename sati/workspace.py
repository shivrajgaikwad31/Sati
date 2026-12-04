"""Isolated workspaces: agents edit a copy, the Master applies changes after approval.

Audit finding: with --allow-edits, Claude Code wrote edits straight into the
project during the agent session, before the Master's validation and approval.
Now each edit-capable agent works in a temporary copy. Its changes come back as
FileChange records, and the Master applies them only after the result has been
validated and approved. A change is rejected as a conflict if the file changed
in the project since the copy was made.

Review fixes: applying is all-or-nothing (staged, then swapped in, rolled back
on error); files too large to track are never mistaken for deletions; symlinks
are never followed; output written under skipped folders is reported, not lost.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from sati.context import SKIP_DIRS
from sati.models import FileChange

MAX_TRACKED_BYTES = 5_000_000
UNTRACKED = ""  # snapshot value for a file present but too large to hash
STAGE_SUFFIX = ".sati-stage"
MAX_LISTED = 5


class UnsafePathError(ValueError):
    """A change tried to write outside the project root."""


class ApplyError(OSError):
    """Applying changes failed; the project was restored to its previous state."""


@dataclass(frozen=True)
class WorkspaceDiff:
    changes: tuple[FileChange, ...]
    notes: tuple[str, ...]  # changes that could not be carried over, for the report


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _files(root: Path, *, skipped: bool = False) -> Iterator[tuple[str, Path]]:
    """Regular files (never symlinks) inside, or with ``skipped`` only under, SKIP_DIRS."""
    for dirpath, dirnames, filenames in os.walk(root):
        inside_skip = any(part in SKIP_DIRS for part in Path(dirpath).relative_to(root).parts)
        if not skipped:
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        if skipped and not inside_skip:
            continue
        for name in filenames:
            path = Path(dirpath, name)
            if not path.is_symlink() and path.is_file():
                yield path.relative_to(root).as_posix(), path


def project_files(root: Path) -> list[str]:
    """Relative POSIX paths of the project's files, skipping SKIP_DIRS."""
    return [rel for rel, _ in _files(root)]


def snapshot(root: Path) -> dict[str, str]:
    """Relative POSIX path -> SHA-256 (or UNTRACKED when too large) for each file."""
    hashes: dict[str, str] = {}
    for rel, path in _files(root):
        try:
            big = path.stat().st_size > MAX_TRACKED_BYTES
            hashes[rel] = UNTRACKED if big else _sha(path)
        except OSError:
            continue
    return hashes


def copy_project(root: Path, dest: Path) -> None:
    # symlinks=True copies links as links: dangling ones no longer break the copy.
    shutil.copytree(root, dest, ignore=shutil.ignore_patterns(*SKIP_DIRS),
                    symlinks=True, dirs_exist_ok=True)


def _listed(paths: list[str]) -> str:
    extra = f" (+{len(paths) - MAX_LISTED} more)" if len(paths) > MAX_LISTED else ""
    return ", ".join(paths[:MAX_LISTED]) + extra


def diff(before: dict[str, str], workspace: Path) -> WorkspaceDiff:
    """Changes made in ``workspace`` relative to the ``before`` snapshot."""
    after = snapshot(workspace)
    changes: list[FileChange] = []
    untracked: list[str] = []
    for rel in sorted(after):
        old, new = before.get(rel), after[rel]
        if UNTRACKED in (old, new):
            if old != new:
                untracked.append(rel)  # crossed the size limit; cannot be applied safely
            continue
        if old is None:
            changes.append(FileChange(rel, "added", (workspace / rel).read_bytes(), None))
        elif new != old:
            changes.append(FileChange(rel, "modified", (workspace / rel).read_bytes(), old))
    for rel in sorted(set(before) - set(after)):
        if before[rel] == UNTRACKED or (workspace / rel).exists():
            continue  # still there (e.g. replaced by a symlink) or never tracked
        changes.append(FileChange(rel, "deleted", None, before[rel]))
    notes = []
    if untracked:
        notes.append(f"not applied (larger than {MAX_TRACKED_BYTES} bytes): "
                     + _listed(untracked))
    dropped = sorted(rel for rel, _ in _files(workspace, skipped=True))
    if dropped:
        notes.append("not applied (written under an ignored folder such as build/ or "
                     "dist/): " + _listed(dropped))
    return WorkspaceDiff(tuple(changes), tuple(notes))


# Files that the Master's own test run would execute or configure. Test files
# themselves are expected agent output; these hook into how everything runs.
EXECUTION_CONFIG_NAMES = frozenset({
    "conftest.py", "sitecustomize.py", "usercustomize.py", "setup.py", "setup.cfg",
    "pyproject.toml", "pytest.ini", "tox.ini", "noxfile.py", "package.json", "Makefile",
    ".npmrc", ".pre-commit-config.yaml"})
EXECUTION_CONFIG_SUFFIXES = (".pth",)
EXECUTION_CONFIG_DIRS = frozenset({".github", ".gitlab", ".circleci"})


def execution_config_paths(changes: tuple[FileChange, ...]) -> list[str]:
    """Changed paths that affect what the Master's test command executes."""
    found = []
    for change in changes:
        parts = Path(change.path).parts
        name = parts[-1] if parts else ""
        if (name in EXECUTION_CONFIG_NAMES or name.endswith(EXECUTION_CONFIG_SUFFIXES)
                or EXECUTION_CONFIG_DIRS & set(parts[:-1])):
            found.append(change.path)
    return found


def is_test_file(rel: str) -> bool:
    """True for common test file layouts: test_*.py, *_test.py, *.test.js/ts, tests/ dirs."""
    parts = Path(rel).parts
    name = parts[-1] if parts else ""
    return (name.startswith("test_") or Path(name).stem.endswith(("_test", ".test", ".spec"))
            or bool({"tests", "test", "__tests__"} & set(parts[:-1])))


def safe_path(root: Path, rel: str) -> Path:
    candidate = (root / rel).resolve()
    base = root.resolve()
    if Path(rel).is_absolute() or ".." in Path(rel).parts or base not in candidate.parents:
        raise UnsafePathError(f"refusing to write outside the project: {rel}")
    return candidate


def conflicts(root: Path, changes: tuple[FileChange, ...]) -> list[str]:
    """Paths whose project copy changed since the agent's workspace was made."""
    found = []
    for change in changes:
        target = safe_path(root, change.path)
        if change.action == "added":
            if target.exists() or target.is_symlink():
                found.append(change.path)
        elif not target.is_file() or _sha(target) != change.base_sha:
            found.append(change.path)
    return found


def apply(root: Path, changes: tuple[FileChange, ...]) -> list[str]:
    """Write all changes into the project, or none of them (raises ApplyError).

    Call only after conflicts() is empty. New content is staged next to each
    target first, then swapped in with os.replace; if any step fails, staged
    files are removed and already replaced or deleted files are restored.
    """
    targets = [(change, safe_path(root, change.path)) for change in changes]
    originals: dict[Path, bytes | None] = {}
    staged: dict[Path, Path] = {}
    done: list[Path] = []
    try:
        for change, target in targets:
            originals[target] = target.read_bytes() if target.is_file() else None
            if change.action != "deleted":
                target.parent.mkdir(parents=True, exist_ok=True)
                stage = target.with_name(target.name + STAGE_SUFFIX)
                stage.write_bytes(change.content or b"")
                staged[target] = stage
        for change, target in targets:
            if change.action == "deleted":
                target.unlink(missing_ok=True)
            else:
                os.replace(staged[target], target)
                del staged[target]  # only once moved, so a failed move is still cleaned up
            done.append(target)
    except OSError as exc:
        _roll_back(done, originals, staged)
        raise ApplyError(f"could not apply changes ({exc}); project left unchanged") from exc
    return [change.path for change, _ in targets]


def _roll_back(done: list[Path], originals: dict[Path, bytes | None],
               staged: dict[Path, Path]) -> None:
    for stage in staged.values():
        stage.unlink(missing_ok=True)
    for target in reversed(done):
        try:
            if originals[target] is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(originals[target])
        except OSError:
            continue  # best effort; the error is reported by the caller
