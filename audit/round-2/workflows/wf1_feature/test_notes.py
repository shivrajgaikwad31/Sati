from notes import NoteStore


def test_add_and_list():
    store = NoteStore()
    store.add("a", "b", ["x"])
    assert [n.title for n in store.all()] == ["a"]


def test_count_by_tag():
    store = NoteStore()
    store.add("a", "b", ["x", "y"])
    store.add("c", "d", ["x", "x"])
    store.add("e", "f")
    assert store.count_by_tag() == {"x": 2, "y": 1}


def test_count_by_tag_empty_store():
    assert NoteStore().count_by_tag() == {}
