from notes import NoteStore


def test_add_and_list():
    store = NoteStore()
    store.add("a", "b", ["x"])
    assert [n.title for n in store.all()] == ["a"]


def test_count_by_tag_returns_empty_dict_for_empty_store():
    store = NoteStore()

    assert store.count_by_tag() == {}


def test_count_by_tag_counts_notes_per_tag():
    store = NoteStore()
    store.add("a", "b", ["x", "y"])
    store.add("c", "d", ["x"])

    assert store.count_by_tag() == {"x": 2, "y": 1}


def test_count_by_tag_counts_duplicate_tag_once_per_note():
    store = NoteStore()
    store.add("a", "b", ["x", "x"])

    assert store.count_by_tag() == {"x": 1}


def test_count_by_tag_ignores_untagged_notes():
    store = NoteStore()
    store.add("a", "b")

    assert store.count_by_tag() == {}


def test_count_by_tag_is_case_sensitive():
    store = NoteStore()
    store.add("a", "b", ["X"])
    store.add("c", "d", ["x"])

    assert store.count_by_tag() == {"X": 1, "x": 1}


def test_count_by_tag_returns_independent_dict():
    store = NoteStore()
    store.add("a", "b", ["x"])

    store.count_by_tag()["x"] = 99

    assert store.count_by_tag() == {"x": 1}
