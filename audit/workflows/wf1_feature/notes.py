"""Minimal in-memory notes store."""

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
        """Map each tag to the number of notes that have it.

        A tag repeated on one note counts once; tags are case-sensitive.
        """
        counts: dict[str, int] = {}
        for note in self._notes:
            for tag in set(note.tags):
                counts[tag] = counts.get(tag, 0) + 1
        return counts
