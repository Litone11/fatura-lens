"""Deterministic parser for the fiscal QR code payload.

The parser only checks *format* (presence, order, syntax). Semantic checks such as
NIF check digits or arithmetic consistency belong to the validation engine, so an
invoice with a syntactically valid but wrong QR is still parsed and then flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from core.qr.schema import FiscalQR, VatBlock

VAT_SUBFIELDS = {
    2: "exempt_base",
    3: "reduced_base",
    4: "reduced_vat",
    5: "intermediate_base",
    6: "intermediate_vat",
    7: "normal_base",
    8: "normal_vat",
}

FIELD_ORDER: tuple[str, ...] = (
    "A", "B", "C", "D", "E", "F", "G", "H",
    *(f"{block}{i}" for block in "IJK" for i in range(1, 9)),
    "L", "M", "N", "O", "P", "Q", "R", "S",
)  # fmt: skip
_FIELD_INDEX = {key: i for i, key in enumerate(FIELD_ORDER)}
REQUIRED_FIELDS = ("A", "B", "C", "D", "E", "F", "G", "H", "I1", "N", "O", "Q", "R")

_BLOCK_REGIONS = {"I": {"PT", "PT-AC", "PT-MA", "0"}, "J": {"PT-AC"}, "K": {"PT-MA"}}

_RE_NIF = re.compile(r"\d{9}")
_RE_DOC_TYPE = re.compile(r"[A-Z]{2}")
_RE_STATUS = re.compile(r"[A-Z]")
_RE_DATE = re.compile(r"\d{8}")
_RE_ATCUD = re.compile(r"[A-Za-z0-9]{8,}-\d+")
_RE_MONEY = re.compile(r"\d{1,13}\.\d{2}")
_RE_CERT = re.compile(r"\d{1,4}")

_MAX_LEN = {"B": 30, "C": 12, "G": 60, "H": 70, "Q": 4, "S": 65}


@dataclass(frozen=True)
class QRFieldError:
    field: str
    reason: str

    def __str__(self) -> str:
        return f"{self.field}: {self.reason}"


class QRParseError(ValueError):
    """Raised when a payload is not a valid fiscal QR code. Carries every problem found."""

    def __init__(self, errors: list[QRFieldError]) -> None:
        self.errors = errors
        super().__init__("; ".join(str(e) for e in errors))


def looks_like_fiscal_qr(payload: str) -> bool:
    """Cheap pre-filter used by the decoder to pick the fiscal QR among several codes."""
    return payload.lstrip().startswith("A:") and "*B:" in payload


def parse_qr(payload: str) -> FiscalQR:
    """Parse a fiscal QR payload such as ``A:123456789*B:999999990*…`` into a :class:`FiscalQR`."""
    errors: list[QRFieldError] = []
    fields = _split_fields(payload.strip(), errors)

    for key in REQUIRED_FIELDS:
        if key not in fields:
            errors.append(QRFieldError(key, "required field missing"))

    data: dict[str, Any] = {}
    data["issuer_nif"] = _match(fields, "A", _RE_NIF, "must be 9 digits", errors)
    data["buyer_nif"] = _text(fields, "B", errors)
    data["buyer_country"] = _text(fields, "C", errors)
    data["doc_type"] = _match(fields, "D", _RE_DOC_TYPE, "must be 2 uppercase letters", errors)
    data["doc_status"] = _match(fields, "E", _RE_STATUS, "must be 1 uppercase letter", errors)
    data["doc_date"] = _date(fields, "F", errors)
    data["doc_id"] = _text(fields, "G", errors)
    data["atcud"] = _atcud(fields, errors)
    data["vat_blocks"] = tuple(_vat_blocks(fields, errors))
    data["not_subject_vat"] = _money(fields, "L", errors)
    data["stamp_duty"] = _money(fields, "M", errors)
    data["total_taxes"] = _money(fields, "N", errors)
    data["gross_total"] = _money(fields, "O", errors)
    data["withholding"] = _money(fields, "P", errors)
    data["hash4"] = _text(fields, "Q", errors)
    if "Q" in fields and len(fields["Q"]) != 4:
        errors.append(QRFieldError("Q", "must be exactly 4 characters"))
    data["certificate_number"] = _match(fields, "R", _RE_CERT, "must be 1-4 digits", errors)
    data["other_info"] = _text(fields, "S", errors) if "S" in fields else None

    if errors:
        raise QRParseError(errors)
    return FiscalQR(**data)


# --------------------------------------------------------------------------- helpers


def _split_fields(payload: str, errors: list[QRFieldError]) -> dict[str, str]:
    fields: dict[str, str] = {}
    last_index = -1
    if not payload:
        errors.append(QRFieldError("payload", "empty"))
        return fields
    for position, chunk in enumerate(payload.split("*")):
        key, sep, value = chunk.partition(":")
        if not sep:
            errors.append(QRFieldError(f"#{position}", f"missing ':' in {chunk!r}"))
            continue
        if key not in _FIELD_INDEX:
            errors.append(QRFieldError(key or f"#{position}", "unknown field"))
            continue
        if key in fields:
            errors.append(QRFieldError(key, "duplicated field"))
            continue
        index = _FIELD_INDEX[key]
        if index < last_index:
            errors.append(QRFieldError(key, f"out of order (after {FIELD_ORDER[last_index]})"))
        last_index = max(last_index, index)
        fields[key] = value
    return fields


def _text(fields: dict[str, str], key: str, errors: list[QRFieldError]) -> str | None:
    value = fields.get(key)
    if value is None:
        return None
    if not value:
        errors.append(QRFieldError(key, "empty value"))
        return None
    max_len = _MAX_LEN.get(key)
    if max_len is not None and len(value) > max_len:
        errors.append(QRFieldError(key, f"longer than {max_len} characters"))
    return value


def _match(
    fields: dict[str, str],
    key: str,
    pattern: re.Pattern[str],
    reason: str,
    errors: list[QRFieldError],
) -> str | None:
    value = fields.get(key)
    if value is None:
        return None
    if not pattern.fullmatch(value):
        errors.append(QRFieldError(key, f"{reason} (got {value!r})"))
        return None
    return value


def _date(fields: dict[str, str], key: str, errors: list[QRFieldError]) -> date | None:
    value = _match(fields, key, _RE_DATE, "must be YYYYMMDD", errors)
    if value is None:
        return None
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        errors.append(QRFieldError(key, f"invalid calendar date {value!r}"))
        return None


def _atcud(fields: dict[str, str], errors: list[QRFieldError]) -> str | None:
    value = _text(fields, "H", errors)
    if value is None or value == "0":
        return value
    if not _RE_ATCUD.fullmatch(value):
        errors.append(
            QRFieldError("H", f"ATCUD must be '<code>-<sequence>' or '0' (got {value!r})")
        )
        return None
    return value


def _money(fields: dict[str, str], key: str, errors: list[QRFieldError]) -> Decimal | None:
    value = _match(fields, key, _RE_MONEY, "must be a non-negative amount with 2 decimals", errors)
    return Decimal(value) if value is not None else None


def _vat_blocks(fields: dict[str, str], errors: list[QRFieldError]) -> list[VatBlock]:
    blocks: list[VatBlock] = []
    for letter, allowed in _BLOCK_REGIONS.items():
        region = fields.get(f"{letter}1")
        subfields = {i: fields[f"{letter}{i}"] for i in VAT_SUBFIELDS if f"{letter}{i}" in fields}
        if region is None:
            if subfields:
                errors.append(
                    QRFieldError(f"{letter}1", "VAT amounts present without fiscal space")
                )
            continue
        if region not in allowed:
            errors.append(
                QRFieldError(f"{letter}1", f"fiscal space must be one of {sorted(allowed)}")
            )
            continue
        if region == "0" and subfields:
            errors.append(QRFieldError(f"{letter}1", "fiscal space '0' cannot have VAT amounts"))
            continue
        amounts = {VAT_SUBFIELDS[i]: _money(fields, f"{letter}{i}", errors) for i in subfields}
        blocks.append(VatBlock(block=letter, region=region, **amounts))
    return blocks
