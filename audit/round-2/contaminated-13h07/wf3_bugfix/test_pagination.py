from pagination import paginate


def test_first_page_has_page_size_items():
    assert paginate(list(range(25)), 0) == list(range(10))


def test_consecutive_pages_do_not_overlap():
    items = list(range(25))
    pages = [paginate(items, p) for p in range(3)]
    assert pages[0] == list(range(0, 10))
    assert pages[1] == list(range(10, 20))
    assert pages[2] == list(range(20, 25))
    assert [i for page in pages for i in page] == items


def test_custom_page_size_has_no_extra_item():
    assert paginate(list(range(10)), 1, page_size=3) == [3, 4, 5]
