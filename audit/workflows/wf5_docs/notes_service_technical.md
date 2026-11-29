# notes_service.py: Technical Reference

## Overview

`notes_service.py` is a small data-access module for a notes store backed by SQLite. It opens a connection to a local database file, searches notes by title, creates notes, and provides a helper for pagination.

The module has no classes. It exposes four functions and one module-level constant.

## Dependencies

| Dependency | Type | Purpose |
|---|---|---|
| `sqlite3` | Python standard library | Database access |

No third-party packages are required.

## Module contents

| Name | Kind | Description |
|---|---|---|
| `API_KEY` | constant (str) | Credential commented as used for the billing service. Not used anywhere in this module. |
| `get_connection()` | function | Opens a SQLite connection to `notes.db`. |
| `search_notes(term)` | function | Returns notes whose title contains `term`. |
| `paginate(items, page, page_size=10)` | function | Returns a slice of `items` for a zero-based page. |
| `create_note(title, body)` | function | Inserts a new note and commits. |

## Database

### Location

`get_connection()` opens `notes.db` using a relative path. The file is resolved against the **current working directory** of the process, not the location of the module. Running the program from a different directory silently creates or uses a different database.

### Expected schema

The module does not create the schema. The database must already contain a table with this structure:

```sql
CREATE TABLE notes (
    id    INTEGER PRIMARY KEY,
    title TEXT,
    body  TEXT
);
```

- `search_notes` selects `id`, `title`, and `body`.
- `create_note` inserts `title` and `body`. `id` is assigned by SQLite if it is an `INTEGER PRIMARY KEY`.

If the table is missing, both `search_notes` and `create_note` raise `sqlite3.OperationalError`.

## Function reference

### `get_connection() -> sqlite3.Connection`

Returns a new connection from `sqlite3.connect("notes.db")`.

- Each call opens a new connection. Connections are not pooled or shared.
- The caller is responsible for closing the connection. The module does not do so.

### `search_notes(term) -> list[tuple]`

Returns all rows from `notes` whose `title` contains `term`, as tuples of `(id, title, body)`.

- Matching uses SQL `LIKE '%term%'`. In SQLite, `LIKE` is case-insensitive for ASCII characters by default.
- `%` and `_` in `term` are treated as LIKE wildcards, not literal characters.
- An empty `term` matches every row.
- Returns an empty list when nothing matches.

**Security warning:** the query is built with an f-string:

```python
f"SELECT id, title, body FROM notes WHERE title LIKE '%{term}%'"
```

`term` is inserted directly into the SQL text. A value containing a single quote can alter the query, which is a SQL injection vulnerability. A harmless apostrophe (for example, `Bob's`) raises `sqlite3.OperationalError`. Crafted input such as `' UNION SELECT ...` can read any other table in `notes.db`, including the `sqlite_master` schema, or bypass the title filter. `sqlite3` executes only one statement per `execute()` call, so stacked statements (`; DROP TABLE notes`) fail. That limits the impact to reading data and running expensive queries, but the function is still unsafe. Callers must not pass untrusted input to this function until it is changed to use a parameterized query, for example:

```python
conn.execute(
    "SELECT id, title, body FROM notes WHERE title LIKE ?",
    (f"%{term}%",),
)
```

### `paginate(items, page, page_size=10) -> list`

Returns the slice of `items` for the given page.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `items` | sequence | required | Any sliceable sequence, such as a list of rows. |
| `page` | int | required | Zero-based page index. |
| `page_size` | int | `10` | Intended number of items per page. |

**Behavior:**

- `start = page * page_size`
- `end = start + page_size + 1`
- Returns `items[start:end]`

**Known defect:** `end` includes one extra item (`+ 1`). Each call returns up to `page_size + 1` items, not `page_size`. Pages therefore overlap by one item: the first item of page *n+1* is also the last item of page *n*. This is probably unintended. It may be deliberate if the caller uses the extra item to detect whether a next page exists. The code and comments do not say which.

**Other notes:**

- Negative `page` or `page_size` values produce unexpected slices and are not validated.
- A `page` beyond the end of `items` returns an empty list.

### `create_note(title, body) -> None`

Inserts one row into `notes` and commits.

- Uses a parameterized query, so `title` and `body` are safe from SQL injection.
- Returns `None`. The new row's `id` is not returned. Use `conn.lastrowid` if the id is needed, which requires changing the function.
- If the insert fails, an exception propagates and no commit occurs. The connection is not closed in that case.

## Error handling

The module does not catch exceptions. Errors from `sqlite3` (for example a missing table, a locked database, or a malformed query) propagate to the caller.

## Resource management

Every call to `search_notes` and `create_note` opens a new connection and never closes it. The connection is released only when garbage collection runs. For long-running processes or many calls, this can exhaust file handles and leave locks held. The recommended pattern is:

```python
conn = get_connection()
try:
    ...
finally:
    conn.close()
```

or `contextlib.closing(get_connection())`.

Note that `sqlite3`'s own context manager (`with conn:`) commits or rolls back a transaction but does **not** close the connection.

## Security issues

1. **SQL injection in `search_notes`.** See the warning above.
2. **Hardcoded credential.** `API_KEY` is a live-looking secret stored in source code, so anyone with access to the source or its version history can read it. It should be moved to an environment variable or a secret store and rotated. The value should be treated as compromised. The constant is unused in this module.

## Concurrency

`get_connection()` uses SQLite's default settings. Concurrent writers may receive `database is locked` errors. The module sets no timeout and enables no WAL mode. Each call uses its own connection, so connections are not shared between threads.

## Known issues summary

| # | Location | Severity | Issue |
|---|---|---|---|
| 1 | `search_notes` | High | SQL injection through f-string query construction. |
| 2 | `API_KEY` | High | Hardcoded secret in source. |
| 3 | `paginate` | Medium | `end` adds an extra item, so pages return `page_size + 1` items and overlap. |
| 4 | All DB functions | Low | Connections are never closed. |
| 5 | `get_connection` | Low | Relative database path depends on the working directory. |
| 6 | `create_note` | Low | Does not return the new note's id. |

## Example

```python
from notes_service import create_note, search_notes, paginate

create_note("Shopping", "Milk, eggs, bread")
create_note("Work plan", "Review the quarterly report")

rows = search_notes("plan")
# [(2, 'Work plan', 'Review the quarterly report')]

all_rows = search_notes("")
page_one = paginate(all_rows, 0, page_size=1)
# Returns two items, not one, because of the paginate defect.
```
