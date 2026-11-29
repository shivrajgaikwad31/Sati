"""Hidden acceptance test for workflow 1 (agents never see this file)."""
from notes import NoteStore


def test_count_by_tag():
    store = NoteStore()
    store.add("a", "", ["work", "home"])
    store.add("b", "", ["work"])
    store.add("c", "", [])
    assert store.count_by_tag() == {"work": 2, "home": 1}
