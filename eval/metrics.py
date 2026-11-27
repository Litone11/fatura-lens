"""Scoring of an extraction against the synthetic ground truth."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from rapidfuzz import fuzz

from core.extraction.normalize import NormalizedInvoice, NormalizedLine
from core.nif import CONSUMIDOR_FINAL

HEADER_FIELDS = (
    "supplier_nif",
    "supplier_name",
    "buyer_nif",
    "doc_type",
    "doc_number",
    "atcud",
    "issue_date",
    "due_date",
    "net_total",
    "tax_total",
    "gross_total",
)
# Fields whose error makes an approved invoice "wrong data" for bookkeeping
CRITICAL_FIELDS = (
    "supplier_nif",
    "buyer_nif",
    "doc_number",
    "issue_date",
    "net_total",
    "tax_total",
    "gross_total",
)
LINE_FIELDS = ("description", "quantity", "unit_price", "vat_rate", "line_total")


def _norm_text(value: str | None) -> str | None:
    if value is None:
        return None
    return " ".join(value.casefold().split()) or None


def values_equal(expected: object, actual: object) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    if isinstance(expected, Decimal) and isinstance(actual, Decimal):
        return abs(expected - actual) <= Decimal("0.005")
    if isinstance(expected, date):
        return expected == actual
    if isinstance(expected, str) and isinstance(actual, str):
        return _norm_text(expected) == _norm_text(actual)
    return expected == actual


@dataclass
class FieldScore:
    correct: int
    total: int
    wrong_fields: list[str]

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 1.0


def _field(invoice: NormalizedInvoice, name: str) -> object:
    value = getattr(invoice, name)
    # 999999990 is the AT code for "no NIF given": the same as no buyer NIF (the
    # validation rules treat them alike, and the stored value comes from the QR code)
    return None if name == "buyer_nif" and value == CONSUMIDOR_FINAL else value


def header_score(expected: NormalizedInvoice, actual: NormalizedInvoice) -> FieldScore:
    wrong = [
        name
        for name in HEADER_FIELDS
        if not values_equal(_field(expected, name), _field(actual, name))
    ]
    return FieldScore(len(HEADER_FIELDS) - len(wrong), len(HEADER_FIELDS), wrong)


def critical_errors(expected: NormalizedInvoice, actual: NormalizedInvoice) -> list[str]:
    return [
        name
        for name in CRITICAL_FIELDS
        if not values_equal(_field(expected, name), _field(actual, name))
    ]


def _line_field_ok(name: str, exp: NormalizedLine, act: NormalizedLine) -> bool:
    if name == "description":
        return (
            fuzz.ratio(_norm_text(exp.description) or "", _norm_text(act.description) or "") >= 90
        )
    return values_equal(getattr(exp, name), getattr(act, name))


def _pair_score(exp: NormalizedLine, act: NormalizedLine) -> int:
    return sum(_line_field_ok(name, exp, act) for name in LINE_FIELDS)


def line_score(expected: Sequence[NormalizedLine], actual: Sequence[NormalizedLine]) -> FieldScore:
    """Greedy one-to-one alignment of lines by number of matching fields, then field
    accuracy over ``len(LINE_FIELDS) * max(len(expected), len(actual))`` slots (missing
    and extra lines count as wrong)."""
    pairs = sorted(
        ((_pair_score(e, a), i, j) for i, e in enumerate(expected) for j, a in enumerate(actual)),
        reverse=True,
    )
    used_e: set[int] = set()
    used_a: set[int] = set()
    correct = 0
    for score, i, j in pairs:
        if i in used_e or j in used_a or score == 0:
            continue
        used_e.add(i)
        used_a.add(j)
        correct += score
    total = len(LINE_FIELDS) * max(len(expected), len(actual))
    wrong = [] if correct == total else ["lines"]
    return FieldScore(correct, total, wrong)


def percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q / 100 * (len(ordered) - 1))))
    return ordered[index]
