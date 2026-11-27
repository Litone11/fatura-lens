"""Duplicate detection: exact (same file / same issuer + ATCUD) and fuzzy (same supplier,
same amount, close dates) for documents without a usable QR code."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from rapidfuzz import fuzz

MatchKind = Literal["exact_file", "exact_atcud", "exact_number", "fuzzy"]


@dataclass(frozen=True)
class DocumentKey:
    invoice_id: int | None
    file_sha256: str
    supplier_nif: str | None
    supplier_name: str | None
    atcud: str | None
    doc_number: str | None
    gross_total: Decimal | None
    issue_date: date | None


@dataclass(frozen=True)
class DuplicateMatch:
    invoice_id: int
    kind: MatchKind
    score: float
    reason: str

    @property
    def exact(self) -> bool:
        return self.kind != "fuzzy"


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def find_duplicates(
    new: DocumentKey,
    existing: Iterable[DocumentKey],
    *,
    window_days: int = 7,
    name_threshold: float = 90,
) -> list[DuplicateMatch]:
    matches: list[DuplicateMatch] = []
    for other in existing:
        if other.invoice_id is None or other.invoice_id == new.invoice_id:
            continue
        if other.file_sha256 == new.file_sha256:
            matches.append(DuplicateMatch(other.invoice_id, "exact_file", 1.0, "identical file"))
            continue
        same_supplier_nif = bool(new.supplier_nif) and new.supplier_nif == other.supplier_nif
        if (
            same_supplier_nif
            and new.atcud
            and new.atcud != "0"
            and _norm(new.atcud) == _norm(other.atcud)
        ):
            matches.append(
                DuplicateMatch(
                    other.invoice_id, "exact_atcud", 1.0, f"same issuer and ATCUD {new.atcud}"
                )
            )
            continue
        if (
            same_supplier_nif
            and new.doc_number
            and _norm(new.doc_number) == _norm(other.doc_number)
        ):
            matches.append(
                DuplicateMatch(
                    other.invoice_id,
                    "exact_number",
                    1.0,
                    f"same issuer and number {new.doc_number}",
                )
            )
            continue
        match = _fuzzy(new, other, window_days, name_threshold)
        if match:
            matches.append(match)
    return sorted(matches, key=lambda m: (not m.exact, -m.score))


def _fuzzy(
    new: DocumentKey, other: DocumentKey, window_days: int, name_threshold: float
) -> DuplicateMatch | None:
    if new.gross_total is None or other.gross_total is None:
        return None
    if abs(new.gross_total - other.gross_total) > Decimal("0.01"):
        return None
    if new.issue_date is None or other.issue_date is None:
        return None
    if abs((new.issue_date - other.issue_date).days) > window_days:
        return None
    if new.supplier_nif and other.supplier_nif:
        if new.supplier_nif != other.supplier_nif:
            return None
        similarity = 100.0
    else:
        similarity = fuzz.token_sort_ratio(_norm(new.supplier_name), _norm(other.supplier_name))
        if similarity < name_threshold:
            return None
    assert other.invoice_id is not None
    days = abs((new.issue_date - other.issue_date).days)
    return DuplicateMatch(
        other.invoice_id,
        "fuzzy",
        round(similarity / 100, 3),
        f"same supplier and amount {new.gross_total}, issued {days} day(s) apart",
    )
