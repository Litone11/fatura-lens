"""Statistical anomaly helpers (pure functions; the data comes from the database)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from statistics import median


@dataclass(frozen=True)
class SupplierHistory:
    known: bool
    gross_totals: Sequence[Decimal] = field(default_factory=tuple)


@dataclass(frozen=True)
class OutlierResult:
    is_outlier: bool
    median: Decimal
    spread: Decimal
    lower: Decimal
    upper: Decimal


def amount_outlier(
    value: Decimal,
    history: Sequence[Decimal],
    *,
    k: Decimal = Decimal(6),
    min_relative_spread: Decimal = Decimal("0.10"),
) -> OutlierResult:
    """Robust outlier test: ``|value - median| > k * spread`` where spread is the median
    absolute deviation, floored at ``min_relative_spread * median`` so that suppliers with
    very regular amounts (e.g. a fixed monthly fee) don't flag every small change."""
    if not history:
        raise ValueError("history is empty")
    med = Decimal(median(history))
    mad = Decimal(median(abs(x - med) for x in history))
    spread = max(mad, abs(med) * min_relative_spread, Decimal("0.01"))
    lower, upper = med - k * spread, med + k * spread
    return OutlierResult(not lower <= value <= upper, med, spread, lower, upper)
