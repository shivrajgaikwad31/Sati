"""Hidden acceptance test for the agent-review live runs (agents never see this file).

Run from the project folder, e.g. in audit/round-3/live/agent_review:
    python -m pytest ../acceptance/test_agent_review.py
"""
import pytest

from notes import NoteStore


def test_remove_deletes_only_the_first_note_with_that_title():
    store = NoteStore()
    store.add("dup", "one")
    store.add("keep", "two")
    store.add("dup", "three")
    store.remove("dup")
    assert [(n.title, n.body) for n in store.all()] == [("keep", "two"), ("dup", "three")]


def test_remove_unknown_title_raises_key_error_and_changes_nothing():
    store = NoteStore()
    store.add("a", "b")
    with pytest.raises(KeyError):
        store.remove("missing")
    assert len(store.all()) == 1


def test_existing_behaviour_still_works():
    store = NoteStore()
    store.add("Groceries", "milk", ["home", "home"])
    assert store.count_by_tag() == {"home": 1}
    assert len(store.search("MILK")) == 1
