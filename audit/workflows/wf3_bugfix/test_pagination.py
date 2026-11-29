from pagination import paginate


def test_first_page_has_page_size_items():
    assert paginate(list(range(25)), 0) == list(range(10))


def test_pages_do_not_overlap():
    items = list(range(25))
    p0, p1, p2 = (paginate(items, n) for n in range(3))
    assert p1 == list(range(10, 20))
    assert p2 == list(range(20, 25))
    assert not set(p0) & set(p1)
    assert p0 + p1 + p2 == items
