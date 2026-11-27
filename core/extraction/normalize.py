"""Convert the LLM's loosely-typed output into domain types (Decimal, date, clean NIFs)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from core.extraction.schemas import ExtractedInvoice
from core.nif import normalize_nif

CENT = Decimal("0.01")
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y")


class NormalizationError(ValueError):
    pass


@dataclass
class NormalizedLine:
    description: str
    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None
    discount: Decimal | None
    vat_rate: Decimal | None
    line_total: Decimal | None


@dataclass
class NormalizedVat:
    vat_rate: Decimal
    taxable_base: Decimal
    vat_amount: Decimal


@dataclass
class NormalizedInvoice:
    supplier_name: str | None = None
    supplier_nif: str | None = None
    supplier_address: str | None = None
    buyer_name: str | None = None
    buyer_nif: str | None = None
    buyer_address: str | None = None
    doc_type: str | None = None
    doc_number: str | None = None
    atcud: str | None = None
    issue_date: date | None = None
    due_date: date | None = None
    payment_terms: str | None = None
    currency: str = "EUR"
    net_total: Decimal | None = None
    tax_total: Decimal | None = None
    gross_total: Decimal | None = None
    vat_summary: list[NormalizedVat] = field(default_factory=list)
    lines: list[NormalizedLine] = field(default_factory=list)


def to_decimal(value: float | str | None, places: str = "0.01") -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = parse_pt_number(value)
    return Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def parse_pt_number(text: str) -> float:
    """Parse '1.234,56', '1 234,56 €' or '1234.56' into a float."""
    cleaned = re.sub(r"[^\d,.\-]", "", text)
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError as exc:
        raise NormalizationError(f"not a number: {text!r}") from exc


def parse_date(text: str | None, field_name: str) -> date | None:
    if text is None or not text.strip():
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    raise NormalizationError(f"{field_name}: unrecognised date {text!r} (expected YYYY-MM-DD)")


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    collapsed = " ".join(text.split())
    return collapsed or None


def _nif(text: str | None) -> str | None:
    if text is None:
        return None
    return normalize_nif(text) or None


def _currency(text: str | None) -> str:
    value = (text or "EUR").strip().upper()
    return {"€": "EUR", "EURO": "EUR", "EUROS": "EUR"}.get(value, value)[:3] or "EUR"


def normalize(extracted: ExtractedInvoice) -> NormalizedInvoice:
    return NormalizedInvoice(
        supplier_name=_clean(extracted.supplier.name),
        supplier_nif=_nif(extracted.supplier.nif),
        supplier_address=_clean(extracted.supplier.address),
        buyer_name=_clean(extracted.buyer.name),
        buyer_nif=_nif(extracted.buyer.nif),
        buyer_address=_clean(extracted.buyer.address),
        doc_type=(extracted.doc_type or "").strip().upper() or None,
        doc_number=_clean(extracted.doc_number),
        atcud=(extracted.atcud or "").replace(" ", "") or None,
        issue_date=parse_date(extracted.issue_date, "issue_date"),
        due_date=parse_date(extracted.due_date, "due_date"),
        payment_terms=_clean(extracted.payment_terms),
        currency=_currency(extracted.currency),
        net_total=to_decimal(extracted.net_total),
        tax_total=to_decimal(extracted.tax_total),
        gross_total=to_decimal(extracted.gross_total),
        vat_summary=[
            NormalizedVat(
                vat_rate=to_decimal(v.vat_rate) or Decimal(0),
                taxable_base=to_decimal(v.taxable_base) or Decimal(0),
                vat_amount=to_decimal(v.vat_amount) or Decimal(0),
            )
            for v in extracted.vat_summary
        ],
        lines=[
            NormalizedLine(
                description=" ".join(ln.description.split()),
                quantity=to_decimal(ln.quantity, "0.0001"),
                unit=_clean(ln.unit),
                unit_price=to_decimal(ln.unit_price, "0.0001"),
                discount=to_decimal(ln.discount),
                vat_rate=to_decimal(ln.vat_rate),
                line_total=to_decimal(ln.line_total),
            )
            for ln in extracted.lines
        ],
    )
