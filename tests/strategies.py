"""Hypothesis strategies shared across tests."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import strategies as st

from core.nif import check_digit
from core.qr.schema import FiscalQR, VatBlock

amounts = st.decimals(
    min_value=Decimal("0.00"), max_value=Decimal("9999999.99"), places=2, allow_nan=False
)
optional_amounts = st.none() | amounts

_SAFE_TEXT = st.text(
    alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 /-.", min_size=1
).filter(lambda s: s == s.strip())  # payloads are stripped, so no edge whitespace


@st.composite
def valid_nifs(draw: st.DrawFn, prefixes: tuple[str, ...] = ("1", "2", "3", "5", "6")) -> str:
    prefix = draw(st.sampled_from(prefixes))
    rest = draw(st.text(alphabet="0123456789", min_size=8 - len(prefix), max_size=8 - len(prefix)))
    body = prefix + rest
    return body + str(check_digit(body))


@st.composite
def vat_blocks(draw: st.DrawFn, block: str, region: str) -> VatBlock:
    return VatBlock(
        block=block,
        region=region,
        exempt_base=draw(optional_amounts),
        reduced_base=draw(optional_amounts),
        reduced_vat=draw(optional_amounts),
        intermediate_base=draw(optional_amounts),
        intermediate_vat=draw(optional_amounts),
        normal_base=draw(optional_amounts),
        normal_vat=draw(optional_amounts),
    )


@st.composite
def fiscal_qrs(draw: st.DrawFn) -> FiscalQR:
    first_region = draw(st.sampled_from(["PT", "PT-AC", "PT-MA", "0"]))
    blocks = [
        VatBlock(block="I", region="0")
        if first_region == "0"
        else draw(vat_blocks("I", first_region))
    ]
    if draw(st.booleans()):
        blocks.append(draw(vat_blocks("J", "PT-AC")))
    if draw(st.booleans()):
        blocks.append(draw(vat_blocks("K", "PT-MA")))
    code = draw(st.text(alphabet="ABCDEFGHJKLMNPQRSTUVWXYZ0123456789", min_size=8, max_size=10))
    return FiscalQR(
        issuer_nif=draw(valid_nifs()),
        buyer_nif=draw(valid_nifs() | st.just("999999990")),
        buyer_country=draw(st.sampled_from(["PT", "ES", "FR", "Desconhecido"])),
        doc_type=draw(st.sampled_from(["FT", "FS", "FR", "NC", "ND"])),
        doc_status=draw(st.sampled_from(["N", "A", "F", "S"])),
        doc_date=draw(st.dates(min_value=date(2013, 1, 1), max_value=date(2030, 12, 31))),
        doc_id=draw(_SAFE_TEXT.filter(lambda s: len(s) <= 60)),
        atcud=draw(st.just("0") | st.integers(1, 99999).map(lambda n: f"{code}-{n}")),
        vat_blocks=tuple(blocks),
        not_subject_vat=draw(optional_amounts),
        stamp_duty=draw(optional_amounts),
        total_taxes=draw(amounts),
        gross_total=draw(amounts),
        withholding=draw(optional_amounts),
        hash4=draw(st.text(alphabet="ABCDEFabcdef0123456789+/=", min_size=4, max_size=4)),
        certificate_number=str(draw(st.integers(0, 9999))),
        other_info=draw(st.none() | _SAFE_TEXT.filter(lambda s: len(s) <= 65)),
    )
