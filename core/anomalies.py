"""Statistical anomaly helpers (pure functions; the data comes from the database)."""

from __future__ import annotations

import math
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
    z_score: float
    median: Decimal
    lower: Decimal
    upper: Decimal


def amount_outlier(
    value: Decimal,
    history: Sequence[Decimal],
    *,
    z_threshold: float = 3.5,
    min_log_spread: float = 0.10,
) -> OutlierResult:
    """Modified z-score (Iglewicz & Hoaglin) on log amounts.

    Invoice amounts are multiplicative and heavy-tailed, so deviations are measured in
    log space: ``z = 0.6745 * (ln(value) - median) / MAD``. The MAD is floored at
    ``min_log_spread`` (≈ ±10%) so suppliers with a fixed monthly fee don't flag every
    small change. Non-positive amounts (credit notes) are never flagged.
    """
    logs = [math.log(float(x)) for x in history if x > 0]
    if not logs:
        raise ValueError("history has no positive amounts")
    med = median(logs)
    mad = max(median(abs(v - med) for v in logs), min_log_spread)
    half_width = z_threshold * mad / 0.6745
    lower = Decimal(str(round(math.exp(med - half_width), 2)))
    upper = Decimal(str(round(math.exp(med + half_width), 2)))
    typical = Decimal(str(round(math.exp(med), 2)))
    if value <= 0:
        return OutlierResult(False, 0.0, typical, lower, upper)
    z = 0.6745 * (math.log(float(value)) - med) / mad
    return OutlierResult(abs(z) > z_threshold, round(z, 2), typical, lower, upper)
