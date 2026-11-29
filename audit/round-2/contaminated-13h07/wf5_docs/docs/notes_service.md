# notes_service.py: Technical Documentation

## Overview

`notes_service.py` is a small data-access module for a notes store kept in a local SQLite database. It provides functions to open a connection, search notes by title, paginate a list of results, and create notes.

- **Module:** `notes_service.py`
- **Dependencies:** Python standard library only (`sqlite3`)
- **Database:** SQLite file `notes.db`, resolved relative to the current working directory
- **Expected table:** `notes` with at least the columns `id`, `title`, `body`. The module does not create this table.

## Public API

### `get_connection() -> sqlite3.Connection`

Opens a new connection to `notes.db` using `sqlite3.connect("notes.db")`.

- The file path is relative. The database used depends on where the process is started.
- Each call returns a new connection. The caller is responsible for closing it.
- If the file does not exist, SQLite creates an empty database. The `notes` table will then be missing and later queries will fail.

### `search_notes(term: str) -> list[tuple]`

Returns notes whose `title` contains `term`.

- Executes `SELECT id, title, body FROM notes WHERE title LIKE '%{term}%'`.
- Returns a list of `(id, title, body)` tuples. Returns an empty list when nothing matches.
- `term` is matched with SQL `LIKE`, so `%` and `_` in the input act as wildcards.
- The matching is case-insensitive for ASCII characters under SQLite's default settings.
- The connection opened inside the function is not closed.

> **Security warning (CWE-89, SQL injection):** `term` is inserted into the SQL string with an f-string. Any caller that passes untrusted input can change the query. For example, `x' UNION SELECT name, sql, NULL FROM sqlite_master --` returns the database schema, and a similar `UNION SELECT` can read any table in `notes.db`. `sqlite3.Connection.execute` runs only one statement per call, so stacked statements such as `'; DROP TABLE notes; --` raise an error instead of running. The main impact is therefore unauthorized reading of data. Legitimate input that contains a single quote, such as `Bob's`, also breaks the query and raises `sqlite3.OperationalError`.
>
> The fix is to use a parameter placeholder: `WHERE title LIKE ? ESCAPE '\'` with the parameter `"%" + escaped_term + "%"`, where `escaped_term` has `\`, `%` and `_` prefixed with `\`. The placeholder stops the injection. The `ESCAPE` clause makes `%` and `_` in user input match literally. This document does not change the code.

### `paginate(items: Sequence, page: int, page_size: int = 10) -> Sequence`

Returns a slice of `items` for a zero-based `page` index.

- `start = page * page_size`
- `end = start + page_size + 1`
- Returns `items[start:end]`

> **Known defect:** `end` adds `1` to the page boundary, so each page returns `page_size + 1` items when that many are available. Items at the start of the next page therefore appear on both pages. The expected behavior is `end = start + page_size`. This document describes the current behavior and does not change the code.

Other behavior:

- `page` is zero-based. `page=0` is the first page.
- Negative `page` values produce unexpected slices because Python slice semantics apply.
- A `page` beyond the end of the list returns an empty list.
- `page_size` is not validated. A value of `0` or less produces an empty or unexpected slice.

### `create_note(title: str, body: str) -> None`

Inserts a row into `notes` with the given `title` and `body`.

- Uses a parameterized query (`?` placeholders), so the values are safe from SQL injection.
- Commits the transaction before returning.
- Returns `None`. It does not return the new row's `id`.
- If the insert fails (for example, the table does not exist), the `sqlite3` exception propagates to the caller.
- The connection is not closed.

## Module-level constants

| Name | Value | Notes |
|------|-------|-------|
| `API_KEY` | hard-coded string | Described as used to call the billing service. Not used by any function in this module. |

> **Security warning (CWE-798, hard-coded credential):** `API_KEY` is a credential written directly in source code. Its `sk-live-` prefix suggests a production key. Anyone who can read the source, its backups or its copies can use it. Treat the key as exposed: revoke and rotate it at the billing provider, then load the new key from an environment variable or a secret manager. Removing the line from the file is not enough, because copies may already exist. This document does not repeat the key value, and other documents should not repeat it either. This document does not change the code.

### Recommended secret handling (for the code fix)

These steps describe the intended remediation. They are not implemented yet.

1. **Rotate first.** Revoke the current key at the billing provider and issue a new one before or alongside the code change. Rotation is required even if the key is never used, because the value has been stored in plain text.
2. **Load from the environment.** Read the key at the point of use, for example `os.environ["BILLING_API_KEY"]`, or from a secret manager. Do not give it a default value in code.
3. **Fail clearly when it is missing.** If a function that calls the billing service runs without the variable set, raise an error that names the missing variable but never prints its value.
4. **Keep it out of files that get shared.** If a local `.env` file is used, add it to `.gitignore` and commit only a `.env.example` with a placeholder such as `BILLING_API_KEY=`.
5. **Keep it out of logs and errors.** Do not log the key, put it in exception messages, or include it in test fixtures. Tests should use a dummy value set through the environment, such as `monkeypatch.setenv`.
6. **Check copies.** Search backups, archives, CI logs and any version history for the old value, and treat every copy as exposed.

`API_KEY` is not used by any function in this module, so the key may not belong here at all. Whoever owns the billing integration should decide whether to move it to that code or remove it after rotation.

## Error handling

The module does not catch exceptions. Errors from `sqlite3` (missing table, locked database, malformed SQL caused by `term`) propagate to the caller.

## Resource management

Connections returned by `get_connection()` are not closed by `search_notes` or `create_note`. Under CPython the connection is closed when it is garbage-collected, but explicit closing or a `with` block is recommended. Note that the `with` statement on a `sqlite3` connection manages the transaction, not the connection lifetime, so `contextlib.closing` is the appropriate tool.

## Known issues summary

| # | Severity | Location | Issue |
|---|----------|----------|-------|
| 1 | Critical | `search_notes` | SQL injection through f-string interpolation of `term`. |
| 2 | Critical | `API_KEY` | Hard-coded secret in source. |
| 3 | High | `paginate` | Off-by-one: returns `page_size + 1` items and duplicates one item across pages. |
| 4 | Medium | `get_connection` and callers | Connections are not closed. |
| 5 | Low | `get_connection` | Relative database path depends on the working directory. |
| 6 | Low | `paginate` | `page` and `page_size` are not validated. |
| 7 | Low | `search_notes` | No `LIMIT`. Every match is loaded into memory before `paginate` runs, so a broad term such as `%` returns the whole table. |
| 8 | Low | `search_notes` | `%` and `_` in user input act as wildcards. This still applies after the injection fix unless the input is escaped. |

## Usage example

```python
from notes_service import create_note, search_notes, paginate

create_note("Shopping", "Milk, eggs, bread")
matches = search_notes("Shop")        # unsafe with untrusted input; see issue 1
first_page = paginate(matches, page=0)
```

## Testing notes

Suggested test cases for a future test suite (pytest):

- `create_note` followed by `search_notes` returns the inserted row.
- `search_notes` with no matches returns `[]`.
- `paginate` returns `page_size` items per page (this test fails until issue 3 is fixed).
- `paginate` with a page beyond the end returns `[]`.
- `search_notes` with a term containing `'` does not raise or alter the query (this test fails until issue 1 is fixed).

Use a temporary database by running tests in a temporary directory with a `notes` table created in setup, since `get_connection` uses a relative path.
