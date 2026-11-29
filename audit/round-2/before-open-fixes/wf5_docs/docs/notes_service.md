# notes_service.py: Technical Reference

`notes_service.py` is a small data-access module for a notes store kept in a local SQLite database file, `notes.db`. It provides functions to search notes, paginate a list of results, and create notes.

## Contents

- Module dependencies
- Configuration
- Public API
- Data model
- Known issues
- Recommended fixes

## Module dependencies

| Dependency | Type | Purpose |
|------------|------|---------|
| `sqlite3` | Standard library | Database access |

No third-party packages are required.

## Configuration

| Name | Type | Location | Description |
|------|------|----------|-------------|
| `API_KEY` | `str` | Module-level constant | Commented as used to call the billing service. Not referenced by any function in this module. |
| Database path | `str` | Hardcoded in `get_connection()` | `"notes.db"`, resolved relative to the current working directory. |

Warning: `API_KEY` is a credential hardcoded in source. See [Known issues](#known-issues).

## Public API

### `get_connection() -> sqlite3.Connection`

Opens a new connection to `notes.db` using `sqlite3.connect`.

- Returns: a new, open connection. The caller is responsible for closing it.
- Side effects: creates `notes.db` if it does not exist.

### `search_notes(term) -> list[tuple]`

Returns notes whose `title` contains `term`, using a SQL `LIKE '%term%'` match. The match is case-insensitive for ASCII characters in SQLite's default configuration.

- Parameters:
  - `term` (`str`): text to search for in the title. It is interpolated directly into the SQL string.
- Returns: a list of tuples `(id, title, body)`, one per matching row. The list is empty when nothing matches.
- Side effects: opens a connection that is never closed.

Example:

```python
from notes_service import search_notes

rows = search_notes("meeting")
for note_id, title, body in rows:
    print(note_id, title)
```

Warning: `term` is inserted into the SQL text without escaping. Do not pass untrusted input. See [Known issues](#known-issues).

### `paginate(items, page, page_size=10) -> list`

Returns a slice of `items` for the given zero-based page.

- Parameters:
  - `items` (`Sequence`): the items to page through.
  - `page` (`int`): zero-based page index.
  - `page_size` (`int`, default `10`): number of items per page.
- Returns: `items[start:end]`, where `start = page * page_size` and `end = start + page_size + 1`.

Note: the slice end is one past the page size, so the function returns `page_size + 1` items when that many remain. See [Known issues](#known-issues).

Example:

```python
from notes_service import paginate

notes = list(range(25))
paginate(notes, 0)   # returns 11 items (0..10), not 10
paginate(notes, 2)   # returns items 20..24
```

### `create_note(title, body) -> None`

Inserts a note with the given title and body.

- Parameters:
  - `title` (`str`): note title.
  - `body` (`str`): note body.
- Returns: `None`.
- Side effects: writes one row to the `notes` table and commits. The connection is never closed.
- Errors: `sqlite3.OperationalError` if the `notes` table does not exist. `sqlite3` errors propagate to the caller.

The insert uses a parameterized query, so `title` and `body` are safe from SQL injection.

## Data model

The module expects a table named `notes` with at least these columns:

| Column | Type (suggested) | Notes |
|--------|------------------|-------|
| `id` | `INTEGER PRIMARY KEY` | Assigned automatically. |
| `title` | `TEXT` | Searched by `search_notes`. |
| `body` | `TEXT` | Returned by `search_notes`. |

The module does not create this table. Create it before first use:

```sql
CREATE TABLE IF NOT EXISTS notes (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body  TEXT NOT NULL
);
```

## Known issues

| Severity | Location | Issue | Impact |
|----------|----------|-------|--------|
| Critical | `API_KEY` (line 3) | A live-looking API key is hardcoded in source. | Anyone with read access to the code can use the key. The key should be treated as exposed. |
| High | `search_notes` | `term` is formatted into the SQL string (SQL injection, CWE-89). | A crafted `term` (for example `' UNION SELECT name, sql, 1 FROM sqlite_master --`) can read any table or schema in the database. `sqlite3.Connection.execute` runs only one statement, so stacked writes such as `'; DROP TABLE notes; --` raise an error instead of running. Ordinary input containing a single quote (for example `Bob's`) also raises `sqlite3.OperationalError`. |
| Low | `search_notes` | `%` and `_` in `term` act as `LIKE` wildcards. This remains true after the parameterized fix below. | `search_notes("%")` returns every note. This matters if callers expect a literal match or if the search should be limited. |
| Info | `search_notes` | Returned `title` and `body` are raw stored text. | If a caller renders results in HTML, it must escape them. Otherwise stored notes can carry cross-site scripting (XSS). |
| Medium | `paginate` | The slice end is `start + page_size + 1`. | Each page returns one extra item, so pages overlap by one item. |
| Medium | `get_connection`, `search_notes`, `create_note` | Connections are not closed. | Connections leak until garbage collection. Repeated calls can exhaust resources. |
| Low | `get_connection` | Database path is hardcoded to the working directory. | Behavior depends on where the program is launched. |
| Low | Module | No table creation, no error handling, no type annotations. | Fails at runtime if the schema is missing. |

## Recommended fixes

These are recommendations only. This document does not change the code.

1. Revoke and rotate the exposed key with the billing provider first. Removing it from source does not help once the key has been copied, shared or committed to version control. Then load it from an environment variable or secret manager. It is unused in this module, so it can probably be removed from this file entirely.
2. Rewrite `search_notes` to use a parameter. To match `%` and `_` literally, escape them too:
   ```python
   escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
   conn.execute(
       "SELECT id, title, body FROM notes WHERE title LIKE ? ESCAPE '\\'",
       (f"%{escaped}%",),
   ).fetchall()
   ```
3. Change `paginate` to `end = start + page_size`.
4. Use `with sqlite3.connect(...) as conn:` or `contextlib.closing` so connections are closed.
5. Add type annotations and tests for each function.
