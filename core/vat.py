"""VAT rate table per fiscal region (mainland, Açores, Madeira) with effective dates."""

from __future__ import annotations

import functools
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from core.qr.schema import FiscalRegion, RateType
from core.settings import get_settings

RateTypeOrExempt = RateType | Literal["exempt"]


class RateSet(BaseModel):
    effective_from: date
    reduced: Decimal
    intermediate: Decimal
    normal: Decimal

    def by_type(self) -> dict[RateType, Decimal]:
        return {"reduced": self.reduced, "intermediate": self.intermediate, "normal": self.normal}


class VatTable(BaseModel):
    regions: dict[str, list[RateSet]]

    def rates(self, region: FiscalRegion, on: date) -> RateSet:
        periods = sorted(self.regions[region], key=lambda p: p.effective_from)
        applicable = [p for p in periods if p.effective_from <= on]
        if not applicable:
            raise LookupError(f"no VAT rates for {region} on {on.isoformat()}")
        return applicable[-1]

    def rate(self, region: FiscalRegion, on: date, rate_type: RateType) -> Decimal:
        return self.rates(region, on).by_type()[rate_type]

    def allowed_rates(self, region: FiscalRegion, on: date) -> set[Decimal]:
        """Rates that may appear on an invoice line (including 0% for exempt lines)."""
        return {Decimal(0), *self.rates(region, on).by_type().values()}

    def rate_type_of(
        self, region: FiscalRegion, on: date, rate: Decimal
    ) -> RateTypeOrExempt | None:
        if rate == 0:
            return "exempt"
        for rate_type, value in self.rates(region, on).by_type().items():
            if value == rate:
                return rate_type
        return None


def load_vat_table(path: Path) -> VatTable:
    raw = yaml.safe_load(path.read_text())
    return VatTable(regions=raw)


@functools.cache
def get_vat_table() -> VatTable:
    return load_vat_table(get_settings().vat_rates_config)
