from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from web.presenters import (
    ago,
    check_text,
    eur,
    money_input,
    number,
    parse_money,
    passed_title,
    percent,
    plain_value,
    price,
    pt_date,
    pt_datetime,
    status_info,
)

NBSP = " "


def test_amounts() -> None:
    assert eur("1234.5") == f"1.234,50{NBSP}€"
    assert eur(Decimal("-3")) == f"-3,00{NBSP}€"
    assert eur(None) == "—"
    assert number(Decimal("1234567.891"), 2) == "1.234.567,89"
    assert number(Decimal("2.5000"), None) == "2,5"
    assert number(Decimal("3.0000"), None) == "3"
    assert percent(Decimal("23.00")) == "23%"
    assert price(Decimal("2.5000")) == "2,50"
    assert price(Decimal("0.12345")) == "0,12345"


def test_dates() -> None:
    assert pt_date(date(2026, 3, 10)) == "10/03/2026"
    assert pt_date("2026-03-10") == "10/03/2026"
    assert pt_date(None) == "—"
    # stored in UTC, shown in Lisbon time (summer: UTC+1)
    assert pt_datetime(datetime(2026, 7, 1, 23, 30, tzinfo=UTC)) == "02/07/2026, 00:30"
    now = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    assert ago(now - timedelta(seconds=20), now) == "agora mesmo"
    assert ago(now - timedelta(minutes=5), now) == "há 5 min"
    assert ago(now - timedelta(hours=3), now) == "há 3 h"
    assert ago(now - timedelta(days=1, hours=1), now) == "ontem"
    assert ago(now - timedelta(days=4), now) == "há 4 dias"


def test_plain_values() -> None:
    assert plain_value("1234.50") == "1.234,50"
    assert plain_value("2026-03-10") == "10/03/2026"
    assert plain_value("500000000") == "500000000"  # a NIF stays as it is
    assert plain_value(None) == "—"


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("1.234,56", "1234.56"),
        ("1234,56 €", "1234.56"),
        ("1234.56", "1234.56"),
        ("1 234,5", "1234.50"),
        ("1.234", "1234.00"),
        ("12.5", "12.50"),
        ("", None),
    ],
)
def test_parse_money(typed: str, stored: str | None) -> None:
    assert parse_money(typed) == stored


def test_parse_money_rejects_text() -> None:
    with pytest.raises(ValueError, match="não é um valor válido"):
        parse_money("doze euros")


def test_money_input_round_trip() -> None:
    assert money_input(Decimal("1234.5")) == "1234,50"
    assert parse_money(money_input(Decimal("1234.5"))) == "1234.50"


def test_check_text() -> None:
    assert check_text("cross.gross_total")[0] == "Total não confere"
    title, text = check_text("arith.line_amount[2]")
    assert title == "Linha 3 não soma"
    title, text = check_text("qr.vat_rate.PT-AC.reduced")
    assert "reduzida" in text
    assert "Açores" in text
    assert check_text("something.new", "raw message") == ("something.new", "raw message")


def test_status_info() -> None:
    assert status_info("auto_approved").tone == "ok"
    assert status_info("needs_review").label == "Para rever"
    assert status_info("weird").label == "weird"


def test_passed_titles_read_as_success() -> None:
    assert passed_title("date.not_future") == "Data não está no futuro"
    assert passed_title("arith.line_amount[0]") == "Linha 1 soma certo"
    assert passed_title("qr.vat_rate.PT.normal") == "IVA do QR code de acordo com a taxa"
    assert passed_title("duplicate.exact") == "Não é repetida"
