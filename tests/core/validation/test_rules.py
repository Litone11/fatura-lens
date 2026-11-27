from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from core.anomalies import SupplierHistory
from core.duplicates import DuplicateMatch
from core.extraction.normalize import NormalizedInvoice, NormalizedLine, NormalizedVat
from core.qr.builder import build_qr
from core.qr.parser import parse_qr
from core.qr.schema import FiscalQR, VatBlock
from core.validation.engine import (
    AnomalyPolicy,
    ValidationPolicy,
    ValidationReport,
    make_context,
    run_validation,
)
from core.validation.types import Severity

TODAY = date(2026, 11, 27)
D = Decimal

QR = FiscalQR(
    issuer_nif="500000000",
    buyer_nif="123456789",
    buyer_country="PT",
    doc_type="FT",
    doc_status="N",
    doc_date=date(2026, 3, 10),
    doc_id="FT 2026A/7",
    atcud="ABCD1234-7",
    vat_blocks=(
        VatBlock(
            block="I",
            region="PT",
            reduced_base=D("10.00"),
            reduced_vat=D("0.60"),
            normal_base=D("100.00"),
            normal_vat=D("23.00"),
        ),
    ),
    total_taxes=D("23.60"),
    gross_total=D("133.60"),
    hash4="abcd",
    certificate_number="1234",
)

EXTRACTED = NormalizedInvoice(
    supplier_name="Exemplo, Lda",
    supplier_nif="500000000",
    buyer_nif="123456789",
    doc_type="FT",
    doc_number="FT 2026A/7",
    atcud="ABCD1234-7",
    issue_date=date(2026, 3, 10),
    net_total=D("110.00"),
    tax_total=D("23.60"),
    gross_total=D("133.60"),
    vat_summary=[
        NormalizedVat(D("6"), D("10.00"), D("0.60")),
        NormalizedVat(D("23"), D("100.00"), D("23.00")),
    ],
    lines=[
        NormalizedLine("Livro", D("2"), "un", D("5.00"), None, D("6"), D("10.00")),
        NormalizedLine("Serviço", D("4"), "h", D("27.50"), D("10.00"), D("23"), D("100.00")),
    ],
)


def validate(
    qr: FiscalQR | None = QR,
    extracted: NormalizedInvoice | None = EXTRACTED,
    payload: str | None = None,
    **kwargs: object,
) -> ValidationReport:
    if payload is None and qr is not None:
        payload = build_qr(qr)
    ctx = make_context(payload, extracted, today=TODAY, policy=ValidationPolicy(), **kwargs)  # type: ignore[arg-type]
    return run_validation(ctx)


def failed(report: ValidationReport) -> set[str]:
    return {r.check_name for r in report.failures}


def test_consistent_invoice_is_auto_approved() -> None:
    report = validate()
    assert failed(report) == set(), report.summary()
    assert report.auto_approve


def test_missing_qr_fails_closed() -> None:
    report = validate(qr=None, payload=None)
    assert "qr.present" in failed(report)
    assert not report.auto_approve


def test_unparsable_qr() -> None:
    report = validate(payload="A:1*B:2")
    assert "qr.parsable" in failed(report)
    parsable = next(r for r in report.results if r.check_name == "qr.parsable")
    assert parsable.message is not None
    assert "required" in parsable.message


def test_cancelled_document() -> None:
    assert "qr.document_status" in failed(validate(QR.model_copy(update={"doc_status": "A"})))


def test_invalid_issuer_nif() -> None:
    bad = QR.model_copy(update={"issuer_nif": "500000001"})
    report = validate(bad, replace(EXTRACTED, supplier_nif="500000001"))
    assert failed(report) == {"qr.issuer_nif_valid"}


def test_qr_internal_arithmetic() -> None:
    report = validate(QR.model_copy(update={"gross_total": D("140.00")}))
    assert {"qr.total_consistent", "cross.gross_total"} <= failed(report)


def test_qr_vat_rate_mismatch() -> None:
    block = QR.vat_blocks[0].model_copy(update={"normal_vat": D("22.00")})
    qr = QR.model_copy(
        update={"vat_blocks": (block,), "total_taxes": D("22.60"), "gross_total": D("132.60")}
    )
    assert "qr.vat_rate.PT.normal" in failed(validate(qr))


def test_madeira_rates() -> None:
    block = VatBlock(block="I", region="PT-MA", normal_base=D("100.00"), normal_vat=D("22.00"))
    qr = QR.model_copy(
        update={"vat_blocks": (block,), "total_taxes": D("22.00"), "gross_total": D("122.00")}
    )
    report = validate(qr, extracted=None)
    assert not {n for n in failed(report) if n.startswith("qr.")}


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"supplier_nif": "500000019"}, "cross.issuer_nif"),
        ({"buyer_nif": "999999990"}, "cross.buyer_nif"),
        ({"issue_date": date(2026, 3, 11)}, "cross.issue_date"),
        ({"doc_number": "FT 2026A/8"}, "cross.doc_number"),
        ({"atcud": "ABCD1234-8"}, "cross.atcud"),
        ({"gross_total": D("133.70")}, "cross.gross_total"),
        ({"tax_total": D("23.70")}, "cross.tax_total"),
    ],
)
def test_cross_field_mismatch(change: dict[str, object], check: str) -> None:
    assert check in failed(validate(extracted=replace(EXTRACTED, **change)))  # type: ignore[arg-type]


def test_cross_tolerates_whitespace_and_case() -> None:
    report = validate(extracted=replace(EXTRACTED, doc_number="ft  2026a/7"))
    assert "cross.doc_number" not in failed(report)


def test_consumer_without_printed_nif() -> None:
    qr = QR.model_copy(update={"buyer_nif": "999999990"})
    report = validate(qr, replace(EXTRACTED, buyer_nif=None))
    assert "cross.buyer_nif" not in failed(report)


def test_line_arithmetic() -> None:
    lines = list(EXTRACTED.lines)
    lines[1] = replace(lines[1], line_total=D("101.00"))
    report = validate(extracted=replace(EXTRACTED, lines=lines))
    assert {"arith.line_amount[1]", "arith.lines_sum_net", "cross.lines_by_rate"} <= failed(report)


def test_vat_summary_mismatch() -> None:
    summary = [
        NormalizedVat(D("6"), D("10.00"), D("0.60")),
        NormalizedVat(D("23"), D("100.00"), D("23.10")),
    ]
    report = validate(extracted=replace(EXTRACTED, vat_summary=summary))
    assert {"cross.vat_summary", "arith.vat_summary_sum"} <= failed(report)


def test_line_rate_not_allowed_in_region() -> None:
    lines = [replace(EXTRACTED.lines[0], vat_rate=D("22"))]
    report = validate(extracted=replace(EXTRACTED, lines=lines))
    assert "vat.line_rates_allowed" in failed(report)


def test_rounding_within_tolerance() -> None:
    lines = list(EXTRACTED.lines)
    lines[0] = replace(lines[0], unit_price=D("5.004"))  # 10.008 printed as 10.00
    assert "arith.line_amount[0]" not in failed(validate(extracted=replace(EXTRACTED, lines=lines)))


def test_future_date() -> None:
    future = date(2027, 1, 1)
    qr = QR.model_copy(update={"doc_date": future})
    report = validate(qr, replace(EXTRACTED, issue_date=future))
    assert "date.not_future" in failed(report)


def test_required_fields() -> None:
    report = validate(extracted=replace(EXTRACTED, gross_total=None, doc_number=None))
    assert "extract.required_fields" in failed(report)


def test_gross_total_must_be_printed() -> None:
    printed = "| Total | 133,60 € |\n| IVA | 23,60 |"
    assert "extract.gross_total_in_document" not in failed(validate(document_text=printed))
    # a model that writes net + VAT instead of a (different) printed total is caught
    report = validate(document_text="| Total | 135,60 € |\n| IVA | 23,60 |")
    assert "extract.gross_total_in_document" in failed(report)
    assert not report.auto_approve
    # not applicable without parsed text
    names = {r.check_name for r in validate().results}
    assert "extract.gross_total_in_document" not in names


def test_no_extraction() -> None:
    assert "extract.available" in failed(validate(extracted=None))


def test_duplicates() -> None:
    exact = DuplicateMatch(4, "exact_atcud", 1.0, "same ATCUD")
    fuzzy = DuplicateMatch(5, "fuzzy", 0.95, "same amount")
    report = validate(duplicates=[exact, fuzzy])
    assert {"duplicate.exact", "duplicate.fuzzy"} <= failed(report)
    assert report.exact_duplicate


def test_unknown_supplier_override_is_non_blocking() -> None:
    policy = ValidationPolicy(severity_overrides={"anomaly.unknown_supplier": Severity.INFO})
    ctx = make_context(
        build_qr(QR), EXTRACTED, today=TODAY, policy=policy, supplier_history=SupplierHistory(False)
    )
    report = run_validation(ctx)
    assert failed(report) == {"anomaly.unknown_supplier"}
    assert report.auto_approve


def test_amount_outlier() -> None:
    policy = ValidationPolicy(anomalies=AnomalyPolicy(min_history=5))

    def check(history: list[Decimal]) -> set[str]:
        ctx = make_context(
            build_qr(QR), EXTRACTED, today=TODAY, policy=policy,
            supplier_history=SupplierHistory(True, history),
        )  # fmt: skip
        return failed(run_validation(ctx))

    assert "anomaly.amount_outlier" not in check([D("130"), D("135"), D("128"), D("140"), D("133")])
    assert "anomaly.amount_outlier" in check([D("10"), D("12"), D("11"), D("9"), D("10")])
    # not enough history with the default policy → check skipped
    short = SupplierHistory(True, [D("10")] * 5)
    assert "anomaly.amount_outlier" not in failed(validate(supplier_history=short))


def test_payload_round_trip_used() -> None:
    assert parse_qr(build_qr(QR)) == QR
