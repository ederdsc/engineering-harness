import pytest
from totals import batch_total


@pytest.mark.parametrize(("amounts", "total"), [([], 0), ([400, -125, 75], 350)])
def test_batch_total_in_cents(amounts: list[int], total: int) -> None:
    assert batch_total(amounts) == total
