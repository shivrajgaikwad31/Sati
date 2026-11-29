# notes_service.py: Technical Documentation

## Overview

`notes_service.py` is a small Python module that stores and searches notes in a SQLite database. It provides four functions: a connection helper, a title search, a pagination helper, and a note creator. It depends only on the Python standard library (`sqlite3`).

## Dependencies

- Python 3.x
- `sqlite3` (standard library)
- A SQLite database file named `notes.db` in the current working directory. The module does not create the database or the `notes` table; both must already exist with the columns `id`, `title`, and `body`, and `id` must be auto-generated (for example `INTEGER PRIMARY KEY`).

## Module Constants

| Name | Value | Purpose |
|------|-------|---------|
| `API_KEY` | string literal | Commented as used to call the billing service. Not used by any function in this module. |

> **Security note:** `API_KEY` is a live-looking credential hardcoded in source. It should be moved to an environment variable or a secrets store, and the exposed key should be rotated. The value is intentionally not reproduced in this document.

## Functions

### `get_connection()`

```python
def get_connection():
    return sqlite3.connect("notes.db")
```

Opens a new SQLite connection to `notes.db` in the current working directory.

- **Returns:** `sqlite3.Connection`
- **Side effects:** Creates `notes.db` if it does not exist (SQLite default behavior).
- **Notes:** Each call opens a new connection. The caller is responsible for closing it; no function in this module does so.

### `search_notes(term)`

```python
def search_notes(term):
```

Returns notes whose title contains `term`.

- **Parameters:**
  - `term` (`str`): Text to search for in the `title` column.
- **Returns:** `list[tuple]`. Each tuple is `(id, title, body)`. Returns an empty list if nothing matches.
- **Query executed:** `SELECT id, title, body FROM notes WHERE title LIKE '%{term}%'`
- **Matching:** `LIKE` is case-insensitive for ASCII characters in SQLite by default. `%` and `_` in `term` act as SQL wildcards.

> **Security warning (SQL injection):** `term` is interpolated directly into the SQL string with an f-string. Input containing a single quote (`'`) breaks the query (for example, searching for `Bob's` raises `sqlite3.OperationalError`), and crafted input (for example, a `UNION SELECT`) can read any other table in `notes.db`, including `sqlite_master`, or bypass the title filter. `sqlite3`'s `execute()` runs only one statement, so stacked statements such as `; DROP TABLE notes` are rejected. That limits the impact to reading data and running expensive queries; it does not make the flaw safe. Use a parameterized query instead:
>
> ```python
> conn.execute(
>     "SELECT id, title, body FROM notes WHERE title LIKE ?",
>     (f"%{term}%",),
> )
> ```

- **Resource note:** The connection is never closed.

### `paginate(items, page, page_size=10)`

```python
def paginate(items, page, page_size=10):
```

Returns a slice of `items` for the requested zero-based page.

- **Parameters:**
  - `items` (`sequence`): List or other sliceable sequence.
  - `page` (`int`): Zero-based page index. `0` is the first page.
  - `page_size` (`int`, default `10`): Number of items per page.
- **Returns:** A slice of `items`.
- **Calculation:**
  - `start = page * page_size`
  - `end = start + page_size + 1`

> **Behavior to be aware of:** `end` is `start + page_size + 1`, so each page returns `page_size + 1` items (one more than `page_size`) when that many remain. For example, `paginate(range(30), 0)` returns 11 items, not 10. If this extra item is meant as a look-ahead for "has next page", the function should document that; otherwise the `+ 1` should be removed.

- **Edge cases:**
  - A page beyond the end returns an empty list.
  - Negative `page` or `page_size` values are not validated and produce unexpected slices.

### `create_note(title, body)`

```python
def create_note(title, body):
```

Inserts a new note and commits the change.

- **Parameters:**
  - `title` (`str`): Note title.
  - `body` (`str`): Note content.
- **Returns:** `None`. The new row ID is not returned.
- **Query executed:** `INSERT INTO notes (title, body) VALUES (?, ?)`, parameterized.
- **Side effects:** Writes to `notes.db` and commits.
- **Errors:** Raises `sqlite3.Error` (for example, if the `notes` table does not exist).
- **Resource note:** The connection is never closed.

## Error Handling

The module does not catch exceptions. Database errors from `sqlite3` propagate to the caller.

## Known Issues

| # | Location | Issue | Suggested fix |
|---|----------|-------|---------------|
| 1 | `API_KEY` | Hardcoded credential in source | Load from environment variable or secrets manager; rotate the key |
| 2 | `search_notes` | SQL injection via f-string interpolation | Use `?` placeholders |
| 3 | `paginate` | Returns `page_size + 1` items | Confirm intent; remove `+ 1` or document it |
| 4 | `get_connection` callers | Connections are never closed | Use `contextlib.closing(get_connection())` or `try`/`finally: conn.close()`. `with sqlite3.connect(...) as conn:` only commits or rolls back and does **not** close the connection |
| 5 | Module | No table creation or schema management | Add an initialization step if needed |
| 6 | `get_connection` | Database path is hardcoded to the working directory | Make the path configurable |

## Example Usage

```python
from notes_service import create_note, search_notes, paginate

create_note("Shopping", "Milk, eggs, bread")
create_note("Work", "Quarterly report due Friday")

matches = search_notes("Work")
print(matches)  # [(2, 'Work', 'Quarterly report due Friday')]

page_items = paginate(list(range(30)), page=1)
print(len(page_items))  # 11 (page_size + 1, see Known Issues #3)
```
