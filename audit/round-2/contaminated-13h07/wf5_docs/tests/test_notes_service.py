import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import notes_service  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    conn = notes_service.get_connection()
    conn.execute(
        "CREATE TABLE notes (id INTEGER PRIMARY KEY, title TEXT, body TEXT)"
    )
    conn.commit()
    conn.close()
    return tmp_path


def test_create_note_persists_row(db):
    notes_service.create_note("Shopping", "Milk")
    assert notes_service.search_notes("Shop") == [(1, "Shopping", "Milk")]


def test_search_returns_empty_list_when_no_match(db):
    notes_service.create_note("Shopping", "Milk")
    assert notes_service.search_notes("zzz") == []


def test_search_matches_substring_case_insensitively(db):
    notes_service.create_note("Shopping", "Milk")
    assert len(notes_service.search_notes("hop")) == 1
    assert len(notes_service.search_notes("SHOP")) == 1


def test_create_note_handles_quotes_safely(db):
    notes_service.create_note("O'Brien", "it's fine")
    assert notes_service.search_notes("Brien")[0][2] == "it's fine"


def test_paginate_first_page_returns_page_size_items():
    items = list(range(25))
    assert notes_service.paginate(items, 0) == items[0:10]


def test_paginate_last_partial_page():
    items = list(range(25))
    assert notes_service.paginate(items, 2) == items[20:25]


def test_paginate_beyond_end_is_empty():
    assert notes_service.paginate(list(range(5)), 3) == []


@pytest.mark.xfail(reason="DEFECT: paginate returns page_size + 1 items", strict=True)
def test_paginate_pages_do_not_overlap():
    items = list(range(25))
    page0 = notes_service.paginate(items, 0)
    page1 = notes_service.paginate(items, 1)
    assert len(page0) == 10
    assert not set(page0) & set(page1)


@pytest.mark.xfail(reason="DEFECT: search_notes is SQL-injectable", strict=True)
def test_search_does_not_treat_input_as_sql(db):
    notes_service.create_note("Shopping", "Milk")
    assert notes_service.search_notes("zzz' OR '1'='1") == []


@pytest.mark.xfail(reason="DEFECT: search_notes leaks its connection", strict=True)
def test_search_closes_connection(db, monkeypatch):
    closed = []
    real = notes_service.get_connection

    class Spy:
        def __init__(self, conn):
            self._c = conn

        def execute(self, *a, **k):
            return self._c.execute(*a, **k)

        def close(self):
            closed.append(True)
            self._c.close()

    monkeypatch.setattr(notes_service, "get_connection", lambda: Spy(real()))
    notes_service.search_notes("a")
    assert closed
