"""Hidden regression tests for workflow 3 (agents never see this file)."""
from pagination import paginate


def test_pages_do_not_overlap():
    items = list(range(25))
    assert paginate(items, 1) == list(range(10, 20))
    assert paginate(items, 2) == list(range(20, 25))
    assert paginate(items, 3) == []
