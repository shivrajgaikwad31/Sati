def paginate(items, page, page_size=10):
    """Return one page of items (pages start at 0)."""
    start = page * page_size
    end = start + page_size
    return items[start:end]
