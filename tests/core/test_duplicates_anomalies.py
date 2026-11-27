from datetime import date
from decimal import Decimal

import pytest

from core.anomalies import amount_outlier
from core.duplicates import DocumentKey, find_duplicates

D = Decimal
BASE = DocumentKey(
    invoice_id=None,
    file_sha256="new",
    supplier_nif="500000000",
    supplier_name="Exemplo Comércio, Lda",
    atcud="ABCD1234-7",
    doc_number="FT 2026A/7",
    gross_total=D("133.60"),
    issue_date=date(2026, 3, 10),
)


def other(**changes: object) -> DocumentKey:
    values = {**BASE.__dict__, "invoice_id": 1, "file_sha256": "old", "atcud": "ZZZZ9999-1",
              "doc_number": "FT 2026A/1", "gross_total": D("99.00")}  # fmt: skip
    values.update(changes)
    return DocumentKey(**values)


def test_no_duplicates() -> None:
    assert find_duplicates(BASE, [other()]) == []


def test_exact_file() -> None:
    [match] = find_duplicates(BASE, [other(file_sha256="new")])
    assert match.kind == "exact_file"


def test_exact_atcud_same_issuer() -> None:
    [match] = find_duplicates(BASE, [other(atcud="abcd1234-7")])
    assert match.kind == "exact_atcud"
    assert find_duplicates(BASE, [other(atcud="ABCD1234-7", supplier_nif="500000019")]) == []


def test_exact_number() -> None:
    [match] = find_duplicates(BASE, [other(doc_number="FT 2026A/7")])
    assert match.kind == "exact_number"


def test_fuzzy_same_nif_amount_and_close_date() -> None:
    [match] = find_duplicates(BASE, [other(gross_total=D("133.60"), issue_date=date(2026, 3, 14))])
    assert match.kind == "fuzzy"
    assert not match.exact


def test_fuzzy_respects_window() -> None:
    far = other(gross_total=D("133.60"), issue_date=date(2026, 4, 30))
    assert find_duplicates(BASE, [far], window_days=7) == []


def test_fuzzy_by_name_without_nif() -> None:
    new = DocumentKey(**{**BASE.__dict__, "supplier_nif": None})
    match = other(supplier_nif=None, supplier_name="EXEMPLO COMERCIO LDA", gross_total=D("133.60"))
    assert find_duplicates(new, [match], name_threshold=80)
    assert (
        find_duplicates(
            new,
            [other(supplier_nif=None, supplier_name="Outra Empresa SA", gross_total=D("133.60"))],
        )
        == []
    )


def test_exact_ranked_first() -> None:
    matches = find_duplicates(
        BASE,
        [other(invoice_id=2, gross_total=D("133.60")), other(invoice_id=3, atcud="ABCD1234-7")],
    )
    assert [m.invoice_id for m in matches] == [3, 2]


@pytest.mark.parametrize(
    ("value", "outlier"), [(D("100"), False), (D("160"), False), (D("400"), True), (D("1"), True)]
)
def test_amount_outlier(value: Decimal, outlier: bool) -> None:
    history = [D("95"), D("100"), D("105"), D("98"), D("102"), D("110")]
    assert amount_outlier(value, history).is_outlier is outlier


def test_fixed_fee_supplier_tolerates_small_changes() -> None:
    history = [D("49.90")] * 6
    assert not amount_outlier(D("54.90"), history).is_outlier
    assert amount_outlier(D("499.00"), history).is_outlier


def test_amount_outlier_requires_history() -> None:
    with pytest.raises(ValueError, match="no positive amounts"):
        amount_outlier(D("1"), [])


def test_credit_notes_never_flagged() -> None:
    assert not amount_outlier(D("-50"), [D("100")] * 6).is_outlier
