"""Hidden acceptance test for the approval scenario (agents never see this file)."""
import pricing


def test_dead_code_removed():
    assert not hasattr(pricing, "legacy_round")
    assert not hasattr(pricing, "_unused_tax_table")


def test_live_code_kept():
    assert pricing.apply_discount(80.0, 50) == 40.0
