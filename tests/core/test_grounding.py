from decimal import Decimal

import pytest

from core.extraction.grounding import amount_is_printed, printed_amounts

D = Decimal


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("Total: 1.234,56 €", "1234.56"),
        ("TOTAL EUR 1 234,56", "1234.56"),
        ("Total 1 234,56", "1234.56"),
        ("Total 1,234.56", "1234.56"),
        ("Total 1234.5", "1234.50"),
        ("| Total | 12,30 € |", "12.30"),
        ("Total a pagar: 7.890,00EUR", "7890.00"),
        ("Total 1.234 €", "1234.00"),
        ("Nota de crédito -12,30", "12.30"),
        ("2 12,50 25,00", "25.00"),
    ],
)
def test_amount_formats(text: str, amount: str) -> None:
    assert amount_is_printed(D(amount), text)


def test_signs_are_ignored() -> None:
    assert amount_is_printed(D("-12.30"), "Total 12,30")


def test_absent_amount() -> None:
    text = "Subtotal 100,00 IVA 23,00 Total 124,00"
    assert not amount_is_printed(D("123.00"), text)
    assert {D("100.00"), D("23.00"), D("124.00")} <= printed_amounts(text)


def test_no_numbers() -> None:
    assert printed_amounts("Fatura sem valores") == set()
