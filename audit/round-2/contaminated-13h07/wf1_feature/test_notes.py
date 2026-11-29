from notes import NoteStore


def test_add_and_list():
    store = NoteStore()
    store.add("a", "b", ["x"])
    assert [n.title for n in store.all()] == ["a"]


def test_count_by_tag_counts_notes_per_tag():
    store = NoteStore()
    store.add("a", "b", ["x", "y"])
    store.add("c", "d", ["x"])
    store.add("e", "f")

    assert store.count_by_tag() == {"x": 2, "y": 1}


def test_count_by_tag_counts_repeated_tag_once_per_note():
    store = NoteStore()
    store.add("a", "b", ["x", "x"])

    assert store.count_by_tag() == {"x": 1}


def test_count_by_tag_empty_store_returns_empty_dict():
    assert NoteStore().count_by_tag() == {}
