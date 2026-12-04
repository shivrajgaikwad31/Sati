import pytest

from notes import NoteStore


def test_add_and_list():
    store = NoteStore()
    store.add("a", "b", ["x"])
    assert [n.title for n in store.all()] == ["a"]


def test_remove_deletes_note_with_title():
    store = NoteStore()
    store.add("a", "b")
    store.add("c", "d")

    store.remove("a")

    assert [n.title for n in store.all()] == ["c"]


def test_remove_returns_none():
    store = NoteStore()
    store.add("a", "b")

    assert store.remove("a") is None


def test_remove_deletes_only_first_of_duplicate_titles():
    store = NoteStore()
    first = store.add("dup", "first")
    second = store.add("dup", "second")

    store.remove("dup")

    remaining = store.all()
    assert len(remaining) == 1
    assert remaining[0] is second
    assert first not in remaining


def test_remove_preserves_order_of_remaining_notes():
    store = NoteStore()
    for title in ["a", "b", "c", "d"]:
        store.add(title, "body")

    store.remove("b")

    assert [n.title for n in store.all()] == ["a", "c", "d"]


def test_remove_missing_title_raises_key_error_and_keeps_notes():
    store = NoteStore()
    store.add("a", "b")

    with pytest.raises(KeyError) as excinfo:
        store.remove("zzz")

    assert excinfo.value.args == ("zzz",)
    assert [n.title for n in store.all()] == ["a"]


def test_remove_on_empty_store_raises_key_error():
    with pytest.raises(KeyError):
        NoteStore().remove("a")


def test_remove_is_case_sensitive():
    store = NoteStore()
    store.add("A", "b")

    with pytest.raises(KeyError):
        store.remove("a")

    assert [n.title for n in store.all()] == ["A"]


def test_remove_does_not_match_partial_title():
    store = NoteStore()
    store.add("Groceries", "milk")

    with pytest.raises(KeyError):
        store.remove("Groc")

    assert [n.title for n in store.all()] == ["Groceries"]


def test_remove_same_title_twice_raises_key_error_second_time():
    store = NoteStore()
    store.add("a", "b")
    store.remove("a")

    with pytest.raises(KeyError):
        store.remove("a")


def test_search_matches_title():
    store = NoteStore()
    store.add("Groceries", "milk")
    store.add("Work", "report")

    assert [n.title for n in store.search("grocer")] == ["Groceries"]


def test_search_matches_body():
    store = NoteStore()
    store.add("a", "buy milk")
    store.add("b", "write report")

    assert [n.title for n in store.search("milk")] == ["a"]


def test_search_ignores_case_in_query_and_note():
    store = NoteStore()
    store.add("Hello", "WORLD")

    assert len(store.search("hELLO")) == 1
    assert len(store.search("world")) == 1


def test_search_casefolds_non_ascii_text():
    store = NoteStore()
    store.add("Straße", "b")

    assert len(store.search("STRASSE")) == 1


def test_search_returns_note_once_when_title_and_body_match():
    store = NoteStore()
    store.add("cat", "cat")

    assert len(store.search("cat")) == 1


def test_search_returns_matches_in_insertion_order():
    store = NoteStore()
    store.add("x1", "b")
    store.add("y", "b")
    store.add("x2", "b")

    assert [n.title for n in store.search("x")] == ["x1", "x2"]


def test_search_returns_empty_list_when_nothing_matches():
    store = NoteStore()
    store.add("a", "b")

    assert store.search("zzz") == []


def test_search_returns_empty_list_for_empty_store():
    assert NoteStore().search("a") == []


def test_search_with_empty_text_returns_all_notes():
    store = NoteStore()
    store.add("a", "b")
    store.add("c", "d")

    assert store.search("") == store.all()


def test_search_does_not_match_tags():
    store = NoteStore()
    store.add("a", "b", ["urgent"])

    assert store.search("urgent") == []


def test_search_treats_regex_characters_literally():
    store = NoteStore()
    store.add("abc", "b")
    store.add("a.c", "b")

    assert [n.title for n in store.search("a.c")] == ["a.c"]
    assert store.search(".*") == []


def test_search_returns_stored_note_objects():
    store = NoteStore()
    note = store.add("a", "b")

    assert store.search("a")[0] is note


def test_search_returns_independent_list():
    store = NoteStore()
    store.add("a", "b")

    store.search("a").clear()

    assert len(store.all()) == 1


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
