import pytest

import notes_service

SCHEMA = (
    "CREATE TABLE notes ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "title TEXT NOT NULL, body TEXT NOT NULL)"
)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    conn = notes_service.get_connection()
    conn.execute(SCHEMA)
    conn.commit()
    conn.close()
    return tmp_path


def test_create_note_then_search_returns_id_title_body(db):
    notes_service.create_note("Shopping list", "Milk")
    assert notes_service.search_notes("shopping") == [(1, "Shopping list", "Milk")]


def test_search_matches_substring_of_title(db):
    notes_service.create_note("Weekly plan", "x")
    assert len(notes_service.search_notes("ekly")) == 1


def test_search_returns_empty_list_when_no_match(db):
    notes_service.create_note("A", "b")
    assert notes_service.search_notes("zzz") == []


def test_search_does_not_match_body(db):
    notes_service.create_note("A", "needle")
    assert notes_service.search_notes("needle") == []


def test_search_without_table_raises_operational_error(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.chdir(tmp_path)
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        notes_service.search_notes("a")


def test_create_note_rejects_null_title(db):
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        notes_service.create_note(None, "body")


@pytest.mark.xfail(reason="DEFECT: search_notes builds SQL via f-string (SQL injection)", strict=True)
def test_search_treats_quote_as_literal_text(db):
    notes_service.create_note("O'Brien", "b")
    assert notes_service.search_notes("O'Brien") == [(1, "O'Brien", "b")]


@pytest.mark.xfail(reason="DEFECT: search_notes injection returns all rows", strict=True)
def test_search_injection_payload_matches_nothing(db):
    notes_service.create_note("secret", "b")
    assert notes_service.search_notes("zzz' OR '1'='1") == []


def test_get_connection_creates_db_file_in_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    notes_service.get_connection().close()
    assert (tmp_path / "notes.db").exists()


def test_paginate_first_page_first_ten_items():
    assert notes_service.paginate(list(range(25)), 0, 10)[:10] == list(range(10))


@pytest.mark.xfail(reason="DEFECT: paginate off-by-one, returns page_size + 1 items", strict=True)
def test_paginate_page_holds_exactly_page_size_items():
    assert notes_service.paginate(list(range(25)), 0, 10) == list(range(10))


@pytest.mark.xfail(reason="DEFECT: pages overlap by one item", strict=True)
def test_paginate_pages_do_not_overlap():
    items = list(range(25))
    first = notes_service.paginate(items, 0, 10)
    second = notes_service.paginate(items, 1, 10)
    assert not set(first) & set(second)


def test_paginate_page_beyond_end_is_empty():
    assert notes_service.paginate([1, 2], 5, 10) == []
