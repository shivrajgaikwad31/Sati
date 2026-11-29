from pagination import paginate


def test_first_page_starts_at_first_item():
    assert paginate(list(range(25)), 0)[0] == 0


def test_page_has_exactly_page_size_items():
    assert paginate(list(range(25)), 0) == list(range(10))


def test_pages_do_not_overlap():
    items = list(range(25))
    pages = [paginate(items, p) for p in range(3)]
    assert pages == [list(range(10)), list(range(10, 20)), list(range(20, 25))]
    assert [i for page in pages for i in page] == items
