"""The invoice's key fields side by side (QR code vs what was read), and where each value
is printed on the page, so the viewer can mark it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from web.presenters import FIELDS


@dataclass(frozen=True)
class FieldRow:
    key: str
    label: str
    qr: str | None
    extracted: str | None
    kind: str  # "text" | "money" | "date" | "nif"

    @property
    def matches(self) -> bool | None:
        if self.qr is None:
            return None
        return _canonical(self.qr, self.kind) == _canonical(self.extracted, self.kind)


def _canonical(value: str | None, kind: str) -> str | None:
    if value is None:
        return None
    if kind == "money":
        try:
            return f"{Decimal(str(value)):.2f}"
        except InvalidOperation:
            return value
    if kind == "nif":
        return re.sub(r"\D", "", value)
    return " ".join(str(value).upper().split())


def comparison_rows(invoice: dict[str, Any]) -> list[FieldRow]:
    """Key fields side by side: QR code (ground truth) vs what the model read."""
    qr = invoice.get("qr") or {}
    ex = invoice.get("extraction") or {}
    supplier = ex.get("supplier") or {}
    buyer = ex.get("buyer") or {}

    def money(value: Any) -> str | None:
        return None if value is None else f"{Decimal(str(value)):.2f}"

    qr_net = None
    if qr.get("gross_total") is not None and qr.get("total_taxes") is not None:
        qr_net = money(Decimal(str(qr["gross_total"])) - Decimal(str(qr["total_taxes"])))

    def row(key: str, qr_value: Any, extracted: Any, kind: str) -> FieldRow:
        return FieldRow(key, FIELDS[key], qr_value, extracted, kind)

    return [
        row("supplier_nif", qr.get("issuer_nif"), supplier.get("nif"), "nif"),
        row("buyer_nif", qr.get("buyer_nif"), buyer.get("nif"), "nif"),
        row("doc_number", qr.get("doc_id"), ex.get("doc_number"), "text"),
        row("atcud", qr.get("atcud"), ex.get("atcud"), "text"),
        row("issue_date", qr.get("doc_date"), ex.get("issue_date"), "date"),
        row("net_total", qr_net, money(ex.get("net_total")), "money"),
        row("tax_total", money(qr.get("total_taxes")), money(ex.get("tax_total")), "money"),
        row("gross_total", money(qr.get("gross_total")), money(ex.get("gross_total")), "money"),
    ]


# ------------------------------------------------------------------ locating values


def money_variants(value: Decimal) -> list[str]:
    """How an amount may be printed on a Portuguese invoice ("1.234,56", "1 234,56", …)."""
    text = f"{abs(value):.2f}"
    integer, cents = text.split(".")
    groups: list[str] = []
    while integer:
        groups.insert(0, integer[-3:])
        integer = integer[:-3]
    return list(
        dict.fromkeys(
            [
                f"{'.'.join(groups)},{cents}",
                f"{' '.join(groups)},{cents}",
                f"{''.join(groups)},{cents}",
                f"{''.join(groups)}.{cents}",
            ]
        )
    )


def date_variants(value: date) -> list[str]:
    return [value.strftime("%d-%m-%Y"), value.strftime("%d/%m/%Y"), value.isoformat()]


def variants(value: Any, kind: str) -> list[str]:
    if value is None or value == "":
        return []
    if kind == "money":
        try:
            return money_variants(Decimal(str(value)))
        except InvalidOperation:
            return [str(value)]
    if kind == "date":
        try:
            return date_variants(date.fromisoformat(str(value)))
        except ValueError:
            return [str(value)]
    return [str(value)]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text).upper()


def _contains(haystack: str, needle: str) -> bool:
    """``needle`` appears in ``haystack`` and is not part of a longer number
    ("23,60" is not found inside "123,60")."""
    return re.search(rf"(?<!\d){re.escape(needle)}(?!\d)", haystack) is not None


def find_boxes(
    boxes: list[dict[str, Any]], needles: list[str], page: int | None = None
) -> list[dict[str, Any]]:
    wanted = [_squash(n) for n in needles if len(_squash(n)) >= 3]
    return [
        b
        for b in boxes
        if (page is None or b["page"] == page)
        and any(_contains(_squash(b["text"]), w) for w in wanted)
    ]


def values_for_field(invoice: dict[str, Any], field: str) -> tuple[list[Any], str]:
    """Values (QR and extracted) to look for on the page for a failed check's field."""
    ex = invoice.get("extraction") or {}
    line = re.fullmatch(r"lines\[(\d+)\]\.(\w+)", field or "")
    if line:
        index, attr = int(line.group(1)), line.group(2)
        lines = ex.get("lines") or []
        value = lines[index].get(attr) if index < len(lines) else None
        return [value], "money"
    for row in comparison_rows(invoice):
        if row.key == field:
            return [row.qr, row.extracted], row.kind
    return [], "text"


@dataclass(frozen=True)
class Mark:
    """A value located on a page. Coordinates are fractions of the page size."""

    field: str
    label: str
    tone: str  # ok = matches the QR code | bad = involved in a failed check | plain
    page: int
    left: float
    top: float
    right: float
    bottom: float


def page_marks(
    invoice: dict[str, Any], boxes: list[dict[str, Any]], failing_fields: set[str]
) -> dict[int, list[Mark]]:
    """Marks to draw over each page, keyed by page number."""
    marks: dict[int, list[Mark]] = {}
    seen: set[tuple[str, int, float, float]] = set()

    def add(field: str, label: str, tone: str, needles: list[str]) -> None:
        for b in find_boxes(boxes, needles):
            key = (field, b["page"], b["left"], b["top"])
            if key in seen:
                continue
            seen.add(key)
            marks.setdefault(b["page"], []).append(
                Mark(field, label, tone, b["page"], b["left"], b["top"], b["right"], b["bottom"])
            )

    rows = comparison_rows(invoice)
    for row in rows:
        if row.matches is False or row.key in failing_fields:
            tone = "bad"
        elif row.matches:
            tone = "ok"
        else:
            tone = "plain"
        add(
            row.key, row.label, tone, variants(row.extracted, row.kind) + variants(row.qr, row.kind)
        )
    known = {row.key for row in rows}
    for field in sorted(failing_fields - known):
        values, kind = values_for_field(invoice, field)
        needles = [v for value in values for v in variants(value, kind)]
        line = re.fullmatch(r"lines\[(\d+)\]\.\w+", field)
        label = f"Linha {int(line.group(1)) + 1}" if line else FIELDS.get(field, field)
        add(field, label, "bad", needles)
    return marks
