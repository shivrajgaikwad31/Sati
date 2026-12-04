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

    def remove(self, title: str) -> None:
        """Delete the first note with exactly this title.

        Raises KeyError if no note has that title.
        """
        for index, note in enumerate(self._notes):
            if note.title == title:
                del self._notes[index]
                return
        raise KeyError(title)

    def search(self, text: str) -> list[Note]:
        """Return notes whose title or body contains text, ignoring case."""
        needle = text.casefold()
        return [
            note
            for note in self._notes
            if needle in note.title.casefold() or needle in note.body.casefold()
        ]

    def count_by_tag(self) -> dict[str, int]:
        """Return a mapping of tag -> number of notes carrying that tag."""
        counts: dict[str, int] = {}
        for note in self._notes:
            for tag in set(note.tags):
                counts[tag] = counts.get(tag, 0) + 1
        return counts
