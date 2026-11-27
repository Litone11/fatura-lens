from decimal import Decimal

from web.fields import (
    comparison_rows,
    find_boxes,
    money_variants,
    page_marks,
    values_for_field,
    variants,
)

INVOICE = {
    "qr": {
        "issuer_nif": "500000000",
        "buyer_nif": "123456789",
        "doc_id": "FT 2026A/7",
        "atcud": "ABCD1234-7",
        "doc_date": "2026-03-10",
        "total_taxes": "23.60",
        "gross_total": "1233.60",
    },
    "extraction": {
        "supplier": {"nif": "500000000"},
        "buyer": {"nif": "123456789"},
        "doc_number": "FT 2026A/7",
        "atcud": "ABCD1234-7",
        "issue_date": "2026-03-10",
        "net_total": 1210.0,
        "tax_total": 23.6,
        "gross_total": 1243.6,
        "lines": [{"line_total": 10.0}],
    },
}


def test_comparison_rows() -> None:
    rows = {r.key: r for r in comparison_rows(INVOICE)}
    assert rows["supplier_nif"].matches is True
    assert rows["net_total"].qr == "1210.00"
    assert rows["net_total"].matches is True
    assert rows["gross_total"].matches is False
    no_qr = comparison_rows({"extraction": INVOICE["extraction"]})
    assert all(r.matches is None for r in no_qr)


def test_money_variants() -> None:
    assert money_variants(Decimal("1234.5")) == ["1.234,50", "1 234,50", "1234,50", "1234.50"]
    assert money_variants(Decimal("12.3")) == ["12,30", "12.30"]


def test_variants_by_kind() -> None:
    assert "10-03-2026" in variants("2026-03-10", "date")
    assert variants(None, "money") == []
    assert variants("ABC", "text") == ["ABC"]


def test_values_for_field() -> None:
    values, kind = values_for_field(INVOICE, "gross_total")
    assert kind == "money"
    assert values == ["1233.60", "1243.60"]
    assert values_for_field(INVOICE, "lines[0].line_total") == ([10.0], "money")
    assert values_for_field(INVOICE, "unknown") == ([], "text")


BOXES = [
    {
        "page": 1,
        "text": "Total a Pagar 1.243,60 €",
        "left": 0.6,
        "top": 0.5,
        "right": 0.9,
        "bottom": 0.52,
    },
    {"page": 1, "text": "Café", "left": 0.1, "top": 0.3, "right": 0.2, "bottom": 0.32},
    {
        "page": 1,
        "text": "Subtotal 11.243,60",
        "left": 0.1,
        "top": 0.4,
        "right": 0.3,
        "bottom": 0.42,
    },
    {"page": 2, "text": "1.243,60", "left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.12},
    {"page": 1, "text": "NIF: 500000000", "left": 0.1, "top": 0.05, "right": 0.3, "bottom": 0.07},
]


def test_find_boxes_matches_whole_numbers_only() -> None:
    found = find_boxes(BOXES, money_variants(Decimal("1243.60")), page=1)
    # "11.243,60" contains "1.243,60" but is a different amount
    assert [b["text"] for b in found] == ["Total a Pagar 1.243,60 €"]
    assert len(find_boxes(BOXES, money_variants(Decimal("1243.60")))) == 2  # all pages


def test_page_marks() -> None:
    marks = page_marks(INVOICE, BOXES, failing_fields={"gross_total"})
    by_field = {(m.page, m.field): m for page in marks.values() for m in page}
    assert by_field[(1, "supplier_nif")].tone == "ok"  # matches the QR code
    assert by_field[(1, "gross_total")].tone == "bad"  # QR 1233.60, read 1243.60
    assert by_field[(2, "gross_total")].page == 2
    assert all(m.field != "unknown" for page in marks.values() for m in page)


def test_page_marks_for_a_failing_line() -> None:
    boxes = [{"page": 1, "text": "10,00", "left": 0, "top": 0, "right": 0.1, "bottom": 0.1}]
    marks = page_marks(INVOICE, boxes, failing_fields={"lines[0].line_total"})
    [mark] = marks[1]
    assert (mark.field, mark.label, mark.tone) == ("lines[0].line_total", "Linha 1", "bad")
