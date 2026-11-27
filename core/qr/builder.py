"""Serialize a :class:`FiscalQR` back into a QR payload (inverse of :func:`parse_qr`)."""

from __future__ import annotations

from decimal import Decimal

from core.qr.parser import VAT_SUBFIELDS
from core.qr.schema import FiscalQR

_CENT = Decimal("0.01")


def format_amount(value: Decimal) -> str:
    return f"{value.quantize(_CENT):f}"


def build_qr(qr: FiscalQR) -> str:
    """Build the canonical payload. Optional fields set to ``None`` are omitted."""
    parts: list[tuple[str, str | None]] = [
        ("A", qr.issuer_nif),
        ("B", qr.buyer_nif),
        ("C", qr.buyer_country),
        ("D", qr.doc_type),
        ("E", qr.doc_status),
        ("F", qr.doc_date.strftime("%Y%m%d")),
        ("G", qr.doc_id),
        ("H", qr.atcud),
    ]
    for block in sorted(qr.vat_blocks, key=lambda b: b.block):
        parts.append((f"{block.block}1", block.region))
        for index, attr in VAT_SUBFIELDS.items():
            amount: Decimal | None = getattr(block, attr)
            parts.append((f"{block.block}{index}", _amount(amount)))
    parts += [
        ("L", _amount(qr.not_subject_vat)),
        ("M", _amount(qr.stamp_duty)),
        ("N", format_amount(qr.total_taxes)),
        ("O", format_amount(qr.gross_total)),
        ("P", _amount(qr.withholding)),
        ("Q", qr.hash4),
        ("R", qr.certificate_number),
        ("S", qr.other_info),
    ]
    chunks = []
    for key, value in parts:
        if value is None:
            continue
        if "*" in value:
            raise ValueError(f"field {key} cannot contain '*': {value!r}")
        chunks.append(f"{key}:{value}")
    return "*".join(chunks)


def _amount(value: Decimal | None) -> str | None:
    return None if value is None else format_amount(value)
