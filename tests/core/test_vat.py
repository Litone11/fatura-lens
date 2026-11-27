from datetime import date
from decimal import Decimal

import pytest

from core.vat import get_vat_table


@pytest.mark.parametrize(
    ("region", "on", "expected"),
    [
        ("PT", date(2026, 1, 1), (6, 13, 23)),
        ("PT-AC", date(2021, 6, 30), (4, 9, 18)),
        ("PT-AC", date(2021, 7, 1), (4, 9, 16)),
        ("PT-MA", date(2024, 9, 30), (5, 12, 22)),
        ("PT-MA", date(2024, 10, 1), (4, 12, 22)),
    ],
)
def test_rates_by_region_and_date(region: str, on: date, expected: tuple[int, int, int]) -> None:
    rates = get_vat_table().rates(region, on)  # type: ignore[arg-type]
    assert (rates.reduced, rates.intermediate, rates.normal) == tuple(map(Decimal, expected))


def test_rate_type_of() -> None:
    table = get_vat_table()
    on = date(2026, 3, 1)
    assert table.rate_type_of("PT", on, Decimal(23)) == "normal"
    assert table.rate_type_of("PT-MA", on, Decimal(12)) == "intermediate"
    assert table.rate_type_of("PT", on, Decimal(0)) == "exempt"
    assert table.rate_type_of("PT", on, Decimal(22)) is None
    assert Decimal(0) in table.allowed_rates("PT-AC", on)


def test_unknown_period() -> None:
    with pytest.raises(LookupError):
        get_vat_table().rates("PT", date(2000, 1, 1))
