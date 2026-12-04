import pytest

from notes import NoteStore


def test_add_and_list():
    store = NoteStore()
    store.add("a", "b", ["x"])
    assert [n.title for n in store.all()] == ["a"]


def test_remove_deletes_matching_note_and_returns_none():
    store = NoteStore()
    store.add("a", "b")

    result = store.remove("a")

    assert result is None
    assert store.all() == []


def test_remove_deletes_only_first_of_duplicate_titles():
    store = NoteStore()
    first = store.add("dup", "first")
    second = store.add("dup", "second")

    store.remove("dup")

    assert store.all() == [second]
    assert first not in store.all()


def test_remove_keeps_other_notes_in_order():
    store = NoteStore()
    store.add("a", "1")
    store.add("b", "2")
    store.add("c", "3")

    store.remove("b")

    assert [n.title for n in store.all()] == ["a", "c"]


def test_remove_is_case_sensitive():
    store = NoteStore()
    store.add("A", "b")

    with pytest.raises(KeyError):
        store.remove("a")

    assert [n.title for n in store.all()] == ["A"]


def test_remove_does_not_match_partial_title():
    store = NoteStore()
    store.add("groceries", "milk")

    with pytest.raises(KeyError):
        store.remove("grocer")

    assert len(store.all()) == 1


def test_remove_raises_key_error_on_empty_store():
    with pytest.raises(KeyError):
        NoteStore().remove("a")


def test_remove_missing_title_raises_key_error_with_title_and_keeps_notes():
    store = NoteStore()
    store.add("a", "b")

    with pytest.raises(KeyError) as exc:
        store.remove("missing")

    assert exc.value.args[0] == "missing"
    assert [n.title for n in store.all()] == ["a"]


def test_remove_same_title_twice_raises_key_error_second_time():
    store = NoteStore()
    store.add("a", "b")
    store.remove("a")

    with pytest.raises(KeyError):
        store.remove("a")


def test_remove_matches_body_text_not_at_all():
    store = NoteStore()
    store.add("a", "target")

    with pytest.raises(KeyError):
        store.remove("target")

    assert len(store.all()) == 1


def test_remove_matches_empty_title_exactly():
    store = NoteStore()
    store.add("", "b")
    store.add("a", "c")

    store.remove("")

    assert [n.title for n in store.all()] == ["a"]


def test_removed_note_no_longer_appears_in_search_or_tag_counts():
    store = NoteStore()
    store.add("a", "milk", ["x"])

    store.remove("a")

    assert store.search("milk") == []
    assert store.count_by_tag() == {}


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
