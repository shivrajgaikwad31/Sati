import pytest

from pricing import apply_discount


def test_apply_discount():
    assert apply_discount(100.0, 25) == 75.0


def test_apply_discount_rejects_bad_percent():
    with pytest.raises(ValueError):
        apply_discount(10.0, 120)


def test_apply_discount_rejects_negative_percent():
    with pytest.raises(ValueError):
        apply_discount(10.0, -1)


def test_apply_discount_zero_percent_returns_original_price():
    assert apply_discount(19.99, 0) == 19.99


def test_apply_discount_hundred_percent_returns_zero():
    assert apply_discount(50.0, 100) == 0.0


def test_apply_discount_rounds_to_cents():
    assert apply_discount(10.0, 33.333) == 6.67


def test_removed_dead_code_is_no_longer_exposed():
    import pricing

    assert not hasattr(pricing, "legacy_round")
    assert not hasattr(pricing, "_unused_tax_table")
    assert not hasattr(pricing, "math")
