from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings

from core.qr.builder import build_qr
from core.qr.parser import QRParseError, looks_like_fiscal_qr, parse_qr
from core.qr.schema import FiscalQR
from tests.strategies import fiscal_qrs

# Example payload from the AT technical specification for the fiscal QR code.
AT_EXAMPLE = (
    "A:123456789*B:999999990*C:PT*D:FT*E:N*F:20191231*G:FT AB2019/0035*H:CSDF7T5H-0035"
    "*I1:PT*I2:12000.00*I3:15000.00*I4:900.00*I5:50000.00*I6:6500.00*I7:80000.00*I8:18400.00"
    "*J1:PT-AC*J2:10000.00*J3:25000.56*J4:1000.02*J5:75000.00*J6:6750.00*J7:100000.00"
    "*J8:18000.00*K1:PT-MA*K2:5000.00*K3:12500.00*K4:625.00*K5:25000.00*K6:3000.00"
    "*K7:40000.00*K8:8800.00*L:100.00*M:25.00*N:64000.02*O:513600.58*P:100.00*Q:kLp0*R:9999"
    "*S:TB;PT00000000000000000000000;513500.58"
)

MINIMAL = (
    "A:500000000*B:999999990*C:PT*D:FS*E:N*F:20260115*G:FS 1/42*H:JFJ4RFQ3-42"
    "*I1:PT*I7:10.00*I8:2.30*N:2.30*O:12.30*Q:ab12*R:1234"
)


def test_parse_at_example() -> None:
    qr = parse_qr(AT_EXAMPLE)
    assert qr.issuer_nif == "123456789"
    assert qr.buyer_nif == "999999990"
    assert qr.doc_type == "FT"
    assert qr.doc_date == date(2019, 12, 31)
    assert qr.doc_id == "FT AB2019/0035"
    assert qr.atcud == "CSDF7T5H-0035"
    assert [b.region for b in qr.vat_blocks] == ["PT", "PT-AC", "PT-MA"]
    assert qr.vat_blocks[1].reduced_base == Decimal("25000.56")
    assert qr.gross_total == Decimal("513600.58")
    assert qr.withholding == Decimal("100.00")
    assert qr.other_info == "TB;PT00000000000000000000000;513500.58"


def test_at_example_internal_arithmetic() -> None:
    qr = parse_qr(AT_EXAMPLE)
    assert qr.total_vat + (qr.stamp_duty or 0) == qr.total_taxes
    assert qr.total_taxable + (qr.not_subject_vat or 0) + qr.total_taxes == qr.gross_total


def test_build_round_trips_at_example() -> None:
    assert build_qr(parse_qr(AT_EXAMPLE)) == AT_EXAMPLE


def test_minimal_payload() -> None:
    qr = parse_qr(MINIMAL)
    assert qr.vat_blocks[0].normal_base == Decimal("10.00")
    assert qr.net_total == Decimal("10.00")
    assert qr.other_info is None


def test_no_vat_fiscal_space() -> None:
    payload = MINIMAL.replace("*I1:PT*I7:10.00*I8:2.30", "*I1:0").replace("N:2.30", "N:0.00")
    qr = parse_qr(payload)
    assert qr.vat_blocks[0].region == "0"
    assert qr.regions == []


@pytest.mark.parametrize(
    ("payload", "field", "reason"),
    [
        (MINIMAL.replace("A:500000000*", ""), "A", "required"),
        (MINIMAL.replace("A:500000000", "A:50000000"), "A", "9 digits"),
        (MINIMAL.replace("F:20260115", "F:20260231"), "F", "calendar"),
        (MINIMAL.replace("F:20260115", "F:2026-01-15"), "F", "YYYYMMDD"),
        (MINIMAL.replace("H:JFJ4RFQ3-42", "H:ABC-42"), "H", "ATCUD"),
        (MINIMAL.replace("O:12.30", "O:12,30"), "O", "2 decimals"),
        (MINIMAL.replace("O:12.30", "O:-12.30"), "O", "non-negative"),
        (MINIMAL.replace("I1:PT", "I1:ES"), "I1", "fiscal space"),
        (MINIMAL.replace("*I1:PT", ""), "I1", "required"),
        (MINIMAL.replace("I1:PT*I7:10.00", "I1:0*I7:10.00"), "I1", "cannot have VAT"),
        (MINIMAL.replace("Q:ab12", "Q:ab1"), "Q", "4 characters"),
        (MINIMAL.replace("R:1234", "R:12345"), "R", "1-4 digits"),
        (MINIMAL + "*Z:1", "Z", "unknown"),
        (MINIMAL.replace("*C:PT", "*C:PT*C:ES"), "C", "duplicated"),
        (MINIMAL.replace("B:999999990*C:PT", "C:PT*B:999999990"), "B", "out of order"),
        (MINIMAL + "*J1:PT-MA", "J1", "fiscal space"),
        (MINIMAL.replace("*Q:ab12", "*J4:1.00*Q:ab12"), "J1", "without fiscal space"),
        (MINIMAL.replace("*D:FS", "*D:FS*broken"), "#4", "missing ':'"),
    ],
)
def test_invalid_payloads(payload: str, field: str, reason: str) -> None:
    with pytest.raises(QRParseError) as excinfo:
        parse_qr(payload)
    matching = [e for e in excinfo.value.errors if e.field == field]
    assert matching, excinfo.value.errors
    assert any(reason in e.reason for e in matching), matching


def test_collects_all_errors() -> None:
    with pytest.raises(QRParseError) as excinfo:
        parse_qr("A:1*F:x")
    fields = {e.field for e in excinfo.value.errors}
    assert {"A", "F", "B", "O", "R"} <= fields


def test_empty_payload() -> None:
    with pytest.raises(QRParseError, match="empty"):
        parse_qr("   ")


def test_looks_like_fiscal_qr() -> None:
    assert looks_like_fiscal_qr(MINIMAL)
    assert not looks_like_fiscal_qr("https://example.com")


def test_builder_rejects_star_in_values() -> None:
    qr = parse_qr(MINIMAL).model_copy(update={"doc_id": "FS*1"})
    with pytest.raises(ValueError, match="cannot contain"):
        build_qr(qr)


@settings(max_examples=300)
@given(fiscal_qrs())
def test_parse_build_round_trip(qr: FiscalQR) -> None:
    payload = build_qr(qr)
    assert parse_qr(payload) == qr
    assert build_qr(parse_qr(payload)) == payload
