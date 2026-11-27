"""Pure helpers for the review screen: field comparison and locating values on the page."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from PIL import Image, ImageDraw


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
    """Key fields side by side: QR code (ground truth) vs LLM extraction."""
    qr = invoice.get("qr") or {}
    ex = invoice.get("extraction") or {}
    supplier = ex.get("supplier") or {}
    buyer = ex.get("buyer") or {}

    def money(value: Any) -> str | None:
        return None if value is None else f"{Decimal(str(value)):.2f}"

    qr_net = None
    if qr.get("gross_total") is not None and qr.get("total_taxes") is not None:
        qr_net = money(Decimal(qr["gross_total"]) - Decimal(qr["total_taxes"]))
    return [
        FieldRow(
            "supplier_nif", "NIF fornecedor", qr.get("issuer_nif"), supplier.get("nif"), "nif"
        ),
        FieldRow("buyer_nif", "NIF cliente", qr.get("buyer_nif"), buyer.get("nif"), "nif"),
        FieldRow("doc_number", "Número", qr.get("doc_id"), ex.get("doc_number"), "text"),
        FieldRow("atcud", "ATCUD", qr.get("atcud"), ex.get("atcud"), "text"),
        FieldRow("issue_date", "Data", qr.get("doc_date"), ex.get("issue_date"), "date"),
        FieldRow("net_total", "Total s/ IVA", qr_net, money(ex.get("net_total")), "money"),
        FieldRow(
            "tax_total", "IVA", money(qr.get("total_taxes")), money(ex.get("tax_total")), "money"
        ),
        FieldRow(
            "gross_total",
            "Total",
            money(qr.get("gross_total")),
            money(ex.get("gross_total")),
            "money",
        ),
    ]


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


def find_boxes(boxes: list[dict[str, Any]], needles: list[str], page: int) -> list[dict[str, Any]]:
    wanted = [_squash(n) for n in needles if len(_squash(n)) >= 3]
    return [b for b in boxes if b["page"] == page and any(w in _squash(b["text"]) for w in wanted)]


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


def highlight(
    image: Image.Image,
    boxes: list[dict[str, Any]],
    color: tuple[int, int, int] = (220, 38, 38),
    width: int = 3,
) -> Image.Image:
    out = image.convert("RGB").copy()
    draw = ImageDraw.Draw(out, "RGBA")
    w, h = out.size
    for b in boxes:
        rect = (b["left"] * w - 4, b["top"] * h - 3, b["right"] * w + 4, b["bottom"] * h + 3)
        draw.rectangle(rect, outline=(*color, 255), width=width, fill=(*color, 40))
    return out
