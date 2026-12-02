import pytest

from pricing import apply_discount


def test_apply_discount():
    assert apply_discount(100.0, 25) == 75.0


def test_apply_discount_rejects_bad_percent():
    with pytest.raises(ValueError):
        apply_discount(10.0, 120)


def test_apply_discount_zero_percent_returns_original_price():
    assert apply_discount(19.99, 0) == 19.99


def test_apply_discount_full_percent_returns_zero():
    assert apply_discount(50.0, 100) == 0.0


def test_apply_discount_rounds_to_cents():
    # 33.33 * 0.85 = 28.3305 -> 28.33
    assert apply_discount(33.33, 15) == 28.33


def test_apply_discount_rejects_negative_percent():
    with pytest.raises(ValueError, match="between 0 and 100"):
        apply_discount(10.0, -1)


def test_apply_discount_zero_price_returns_zero():
    assert apply_discount(0.0, 50) == 0.0
