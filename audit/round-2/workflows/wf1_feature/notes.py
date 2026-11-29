"""Minimal in-memory notes store."""

from collections import Counter
from dataclasses import dataclass, field


@dataclass
class Note:
    title: str
    body: str
    tags: list[str] = field(default_factory=list)


class NoteStore:
    def __init__(self) -> None:
        self._notes: list[Note] = []

    def add(self, title: str, body: str, tags: list[str] | None = None) -> Note:
        note = Note(title, body, list(tags or []))
        self._notes.append(note)
        return note

    def all(self) -> list[Note]:
        return list(self._notes)

    def count_by_tag(self) -> dict[str, int]:
        """Map each tag to the number of notes having it (duplicates in a note count once)."""
        counts: Counter[str] = Counter()
        for note in self._notes:
            counts.update(set(note.tags))
        return dict(counts)
