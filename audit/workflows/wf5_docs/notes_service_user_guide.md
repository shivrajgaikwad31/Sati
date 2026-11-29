# notes_service: User Guide

`notes_service` lets you save notes, search them by title, and split a list of results into pages.

## Before you start

- Python 3 (no extra packages are needed).
- A SQLite database file named `notes.db` in the folder you run your program from, containing a `notes` table:

  ```sql
  CREATE TABLE notes (
      id    INTEGER PRIMARY KEY,
      title TEXT,
      body  TEXT
  );
  ```

  If the table does not exist, the functions raise an error.

## Quick start

```python
from notes_service import create_note, search_notes, paginate

create_note("Shopping", "Milk, eggs, bread")
create_note("Work plan", "Review the quarterly report")

print(search_notes("plan"))
# [(2, 'Work plan', 'Review the quarterly report')]
```

## Saving a note

```python
create_note(title, body)
```

- `title`: the note's title.
- `body`: the note's text.

Nothing is returned. The note is saved immediately.

## Searching notes

```python
rows = search_notes(term)
```

- Returns every note whose **title** contains `term`.
- Each result is a tuple: `(id, title, body)`.
- The search ignores case for plain letters, so `"plan"` also matches `"Plan"`.
- An empty string returns all notes.
- If nothing matches, you get an empty list.

**Do not pass untrusted input (for example, text typed by another user) directly to `search_notes`.** It is currently vulnerable to SQL injection. See the technical reference.

## Paging through results

```python
page = paginate(items, page_number, page_size=10)
```

- `items`: a list, such as the result of `search_notes`.
- `page_number`: starts at `0` for the first page.
- `page_size`: how many items per page (default 10).

**Note:** the current version returns one more item than `page_size`, and each page repeats the last item of the previous page. For example, with `page_size=10`, page 0 returns 11 items, and the 11th item also appears as the first item on page 1. Plan your display code to handle this, or ask a developer to fix the function.

## Common problems

| Problem | Likely cause |
|---|---|
| `no such table: notes` | The `notes` table has not been created in `notes.db`. |
| Notes seem to be missing | You ran the program from a different folder, so a different `notes.db` was used. |
| `database is locked` | Another program is writing to `notes.db` at the same time. Try again. |
| A search containing an apostrophe (for example, `Bob's`) fails with a syntax error | A known defect in `search_notes` (the same one that causes the SQL injection risk). Search without the apostrophe until it is fixed. |
| A search returns more than you expected | `%` and `_` in your search text act as wildcards. |

## Good to know

- The database file is always `notes.db` in the current working directory. There is no setting to change it.
- The functions do not return a new note's id.
