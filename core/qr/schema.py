"""Typed representation of the Portuguese fiscal QR code (Portaria n.º 195/2020).

Field reference (AT technical specification for the QR code):

====  ===========================================================
A     issuer NIF
B     buyer NIF (``999999990`` for an anonymous final consumer)
C     buyer country
D     document type (FT, FS, FR, NC, ND, …)
E     document status (N normal, A cancelled, …)
F     document date (YYYYMMDD)
G     unique document identifier (e.g. ``FT AB2019/0035``)
H     ATCUD (``<validation code>-<sequence>``, or ``0``)
I1-8  VAT breakdown, first fiscal space (PT, PT-AC, PT-MA, or ``0``)
J1-8  VAT breakdown, Açores (PT-AC)
K1-8  VAT breakdown, Madeira (PT-MA)
L     amount not subject to / not taxed by VAT
M     stamp duty (Imposto do Selo)
N     total taxes (VAT + stamp duty)
O     document total including taxes
P     withholding tax
Q     4 characters of the document hash
R     software certificate number
S     other information
====  ===========================================================

Within each VAT block, positions 2-8 are: exempt base, reduced-rate base, reduced-rate VAT,
intermediate-rate base, intermediate-rate VAT, normal-rate base, normal-rate VAT.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

FiscalRegion = Literal["PT", "PT-AC", "PT-MA"]
VatBlockLetter = Literal["I", "J", "K"]
RateType = Literal["reduced", "intermediate", "normal"]

ZERO = Decimal("0.00")


class VatBlock(BaseModel):
    """One fiscal-space VAT breakdown (fields I*, J* or K*)."""

    model_config = ConfigDict(frozen=True)

    block: VatBlockLetter
    region: FiscalRegion | Literal["0"]
    exempt_base: Decimal | None = None
    reduced_base: Decimal | None = None
    reduced_vat: Decimal | None = None
    intermediate_base: Decimal | None = None
    intermediate_vat: Decimal | None = None
    normal_base: Decimal | None = None
    normal_vat: Decimal | None = None

    @property
    def total_base(self) -> Decimal:
        parts = (self.exempt_base, self.reduced_base, self.intermediate_base, self.normal_base)
        return sum((p for p in parts if p is not None), ZERO)

    @property
    def total_vat(self) -> Decimal:
        parts = (self.reduced_vat, self.intermediate_vat, self.normal_vat)
        return sum((p for p in parts if p is not None), ZERO)

    def rate_pairs(self) -> list[tuple[RateType, Decimal, Decimal]]:
        """(rate type, taxable base, VAT amount) for each rate present in the block."""
        pairs: list[tuple[RateType, Decimal, Decimal]] = []
        for rate, base, vat in (
            ("reduced", self.reduced_base, self.reduced_vat),
            ("intermediate", self.intermediate_base, self.intermediate_vat),
            ("normal", self.normal_base, self.normal_vat),
        ):
            if base is not None or vat is not None:
                pairs.append((rate, base or ZERO, vat or ZERO))  # type: ignore[arg-type]
        return pairs


class FiscalQR(BaseModel):
    """Decoded contents of an invoice's fiscal QR code."""

    model_config = ConfigDict(frozen=True)

    issuer_nif: str  # A
    buyer_nif: str  # B
    buyer_country: str  # C
    doc_type: str  # D
    doc_status: str  # E
    doc_date: date  # F
    doc_id: str  # G
    atcud: str  # H
    vat_blocks: tuple[VatBlock, ...]  # I*, J*, K*
    not_subject_vat: Decimal | None = None  # L
    stamp_duty: Decimal | None = None  # M
    total_taxes: Decimal  # N
    gross_total: Decimal  # O
    withholding: Decimal | None = None  # P
    hash4: str  # Q
    certificate_number: str  # R
    other_info: str | None = None  # S

    @property
    def total_vat(self) -> Decimal:
        return sum((b.total_vat for b in self.vat_blocks), ZERO)

    @property
    def total_taxable(self) -> Decimal:
        """All VAT bases (including exempt) across fiscal spaces."""
        return sum((b.total_base for b in self.vat_blocks), ZERO)

    @property
    def regions(self) -> list[FiscalRegion]:
        return [b.region for b in self.vat_blocks if b.region != "0"]

    @property
    def net_total(self) -> Decimal:
        """Gross total minus all taxes."""
        return self.gross_total - self.total_taxes
