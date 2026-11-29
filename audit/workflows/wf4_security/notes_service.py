import sqlite3

API_KEY = "sk-live-1234567890abcdef"  # used to call the billing service


def get_connection():
    return sqlite3.connect("notes.db")


def search_notes(term):
    conn = get_connection()
    rows = conn.execute(
        f"SELECT id, title, body FROM notes WHERE title LIKE '%{term}%'"
    ).fetchall()
    return rows


def paginate(items, page, page_size=10):
    start = page * page_size
    end = start + page_size + 1
    return items[start:end]


def create_note(title, body):
    conn = get_connection()
    conn.execute("INSERT INTO notes (title, body) VALUES (?, ?)", (title, body))
    conn.commit()
