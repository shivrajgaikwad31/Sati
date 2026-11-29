# notes_service: User Guide

`notes_service.py` lets you save and search short notes stored in a local file called `notes.db`.

## Before you start

1. Make sure a `notes` table exists in `notes.db`. Run this once:

   ```sql
   CREATE TABLE IF NOT EXISTS notes (
       id    INTEGER PRIMARY KEY AUTOINCREMENT,
       title TEXT NOT NULL,
       body  TEXT NOT NULL
   );
   ```

2. Run your code from the folder that contains `notes.db`. The file is created there if it does not exist.

## Create a note

```python
from notes_service import create_note

create_note("Shopping list", "Milk, eggs, bread")
```

## Search notes by title

```python
from notes_service import search_notes

for note_id, title, body in search_notes("shopping"):
    print(note_id, title, body)
```

- The search matches any part of the title.
- If nothing matches, you get an empty list.
- Search returns `(id, title, body)` for each match.

## Page through results

```python
from notes_service import paginate

all_items = list(range(25))
first_page = paginate(all_items, page=0, page_size=10)
second_page = paginate(all_items, page=1, page_size=10)
```

- Pages start at `0`.
- Pages are meant to hold `page_size` items each. Currently each page also includes one extra item from the next page. Check results before relying on exact page sizes.

## Common problems

| Problem | Cause and fix |
|---------|---------------|
| `no such table: notes` | Create the table (see "Before you start"). |
| Search finds nothing | Search checks titles only, not bodies. |
| A note appears in the wrong place or in two pages | Known paging issue. See the technical reference. |

## Security notes

- Do not pass untrusted text (for example, text typed by another user) directly to `search_notes`. It is not yet protected against SQL injection, and that text could be used to read the whole database.
- A search term that contains an apostrophe (for example `Bob's`) currently fails with an error. This comes from the same defect.
- `%` and `_` in a search term act as wildcards. Searching for `%` returns every note.
- If you show notes on a web page, escape the title and body first. They are returned exactly as stored.
- `notes.db` is an ordinary, unencrypted file. Anyone who can read the file can read your notes.
- The module file contains a hardcoded API key. Treat it as already exposed. Your developer should revoke and replace the key, not just delete it from the file.

For details on each function, see `notes_service.md` in this folder.
