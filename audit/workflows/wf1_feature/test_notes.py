from notes import NoteStore


def test_add_and_list():
    store = NoteStore()
    store.add("a", "b", ["x"])
    assert [n.title for n in store.all()] == ["a"]


def test_count_by_tag():
    store = NoteStore()
    assert store.count_by_tag() == {}
    store.add("a", "b", ["x", "y"])
    store.add("c", "d", ["x", "x"])
    store.add("e", "f")
    store.add("g", "h", ["X"])
    assert store.count_by_tag() == {"x": 2, "y": 1, "X": 1}
    assert [n.tags for n in store.all()] == [["x", "y"], ["x", "x"], [], ["X"]]
