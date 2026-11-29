# Notes Service: User Guide

This guide explains how to use `notes_service.py` to store and find notes. For internal details, see `notes_service.md`.

## Before you start

1. Make sure Python 3 is installed.
2. Run your code from the folder that holds your `notes.db` file. The notes database is read from the current folder.
3. The database must contain a `notes` table with the columns `id`, `title`, and `body`. The service does not create this table for you.

## Create a note

```python
from notes_service import create_note

create_note("Shopping", "Milk, eggs, bread")
```

The note is saved immediately. The function returns nothing.

## Search notes by title

```python
from notes_service import search_notes

results = search_notes("Shop")
for note_id, title, body in results:
    print(note_id, title, body)
```

- The search looks for the text anywhere in the title.
- If no note matches, you get an empty list.

## Page through results

```python
from notes_service import paginate

matches = search_notes("Shop")
page_one = paginate(matches, page=0)
page_two = paginate(matches, page=1)
```

- Pages start at `0`.
- The default page size is 10.
- Known issue: each page currently shows one extra item, so the first item of the next page can appear twice. Keep this in mind when you show results.

## Warnings

- **Do not pass untrusted text to `search_notes`.** The function is not yet protected against malicious input. Someone who controls the search text can read any data in `notes.db`. Only use it with text you control until the issue is fixed.
- **Search text with an apostrophe fails.** A search such as `Bob's` currently raises an error. This is caused by the same issue.
- **`%` and `_` are wildcards.** `%` matches any text and `_` matches any single character, so searching for `100%` or `my_note` can return more notes than you expect.
- **Keep your credentials private.** The module contains a hard-coded API key. Do not share, copy or publish this file. Do not paste the key into tickets, chats or documents. The key must be revoked and replaced by its owner.

## Troubleshooting

| Problem | Likely cause |
|---------|--------------|
| `no such table: notes` | The `notes.db` file in the current folder has no `notes` table. Create the table first. |
| Notes you expect are missing | You ran the code from a different folder, so a different `notes.db` was opened. |
| Page shows more items than expected | This is the known paging issue described above. |
| `sqlite3.OperationalError` when searching | The search text contains a `'`. See Warnings. |
