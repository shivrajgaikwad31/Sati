import pytest

from pricing import apply_discount


def test_apply_discount():
    assert apply_discount(100.0, 25) == 75.0


def test_apply_discount_rejects_bad_percent():
    with pytest.raises(ValueError):
        apply_discount(10.0, 120)


def test_apply_discount_zero_percent_returns_price_unchanged():
    assert apply_discount(19.99, 0) == 19.99


def test_apply_discount_hundred_percent_returns_zero():
    assert apply_discount(50.0, 100) == 0.0


def test_apply_discount_rejects_negative_percent():
    with pytest.raises(ValueError):
        apply_discount(10.0, -1)


def test_apply_discount_rounds_result_to_cents():
    assert apply_discount(10.0, 33) == 6.7


def test_apply_discount_zero_price_returns_zero():
    assert apply_discount(0.0, 50) == 0.0
