# Notes Service: User Guide

This guide explains how to save, search, and page through notes using `notes_service.py`.

## Before You Start

1. Make sure a database file named `notes.db` exists in the folder you run your program from, and that it contains a `notes` table with `id`, `title`, and `body` columns.
2. Run your code from that folder, or the program will look for a different `notes.db`.

## Save a Note

```python
from notes_service import create_note

create_note("Shopping", "Milk, eggs, bread")
```

The note is saved immediately. The function does not return an ID.

## Search Notes by Title

```python
from notes_service import search_notes

results = search_notes("shop")
for note_id, title, body in results:
    print(note_id, title, body)
```

- The search matches any part of the title, so `"shop"` finds `"Shopping list"`.
- Searching is not case-sensitive for common letters.
- If nothing matches, you get an empty list.

## Show Results a Page at a Time

```python
from notes_service import paginate

all_results = search_notes("note")
page_one = paginate(all_results, page=0, page_size=5)
page_two = paginate(all_results, page=1, page_size=5)
```

- Page numbers start at `0`.
- A page that is past the end of the results is empty.
- Note: each page currently shows one extra item beyond `page_size`, and that item is repeated at the start of the next page. This is a known issue.

## Troubleshooting

| Problem | Cause and fix |
|---------|---------------|
| `no such table: notes` | The `notes` table does not exist. Create it (see the technical reference). |
| Notes are missing | You ran the program from a different folder, so a different `notes.db` was used. |
| Search returns an error when you type a quote (`'`) | Known security issue. Avoid quotes in search text until it is fixed. |

## Safety Notes

- Do not put untrusted text into `search_notes` until the SQL injection issue is fixed.
- The module contains a hardcoded API key. Do not share this file publicly.

For details on how each function works, see [notes_service.md](notes_service.md).
