import pytest

from inventory.policy import InsufficientStock, remaining


def test_remaining_stock_is_calculated() -> None:
    assert remaining(5, 3) == 2
    assert remaining(5, 5) == 0


def test_invalid_reservations_are_rejected() -> None:
    with pytest.raises(ValueError, match="positive"):
        remaining(5, 0)
    with pytest.raises(InsufficientStock):
        remaining(5, 6)
