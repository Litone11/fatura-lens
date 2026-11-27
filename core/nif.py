"""Portuguese NIF (Número de Identificação Fiscal) validation.

A NIF has 9 digits. The last one is a mod-11 check digit computed over the first
eight with weights 9..2. The leading digit(s) identify the type of entity.
"""

from __future__ import annotations

import random
from enum import StrEnum

CONSUMIDOR_FINAL = "999999990"
"""NIF used on invoices issued to an anonymous final consumer."""


class NifEntityType(StrEnum):
    INDIVIDUAL = "individual"
    NON_RESIDENT_INDIVIDUAL = "non_resident_individual"
    COMPANY = "company"
    PUBLIC_ENTITY = "public_entity"
    SOLE_TRADER_LEGACY = "sole_trader_legacy"
    ESTATE = "estate"
    NON_RESIDENT_COMPANY = "non_resident_company"
    INVESTMENT_FUND = "investment_fund"
    OFFICIAL_ASSIGNMENT = "official_assignment"
    VAT_REFUND_NON_RESIDENT = "vat_refund_non_resident"
    EXCEPTIONAL_REGIME = "exceptional_regime"
    CONDOMINIUM_OR_IRREGULAR = "condominium_or_irregular"
    NON_RESIDENT_NO_ESTABLISHMENT = "non_resident_no_establishment"
    CIVIL_SOCIETY = "civil_society"


# Longest prefix wins (two-digit prefixes are checked before one-digit ones).
_PREFIXES: dict[str, NifEntityType] = {
    "1": NifEntityType.INDIVIDUAL,
    "2": NifEntityType.INDIVIDUAL,
    "3": NifEntityType.INDIVIDUAL,
    "45": NifEntityType.NON_RESIDENT_INDIVIDUAL,
    "5": NifEntityType.COMPANY,
    "6": NifEntityType.PUBLIC_ENTITY,
    "70": NifEntityType.ESTATE,
    "71": NifEntityType.NON_RESIDENT_COMPANY,
    "72": NifEntityType.INVESTMENT_FUND,
    "74": NifEntityType.ESTATE,
    "75": NifEntityType.ESTATE,
    "77": NifEntityType.OFFICIAL_ASSIGNMENT,
    "78": NifEntityType.VAT_REFUND_NON_RESIDENT,
    "79": NifEntityType.EXCEPTIONAL_REGIME,
    "8": NifEntityType.SOLE_TRADER_LEGACY,
    "90": NifEntityType.CONDOMINIUM_OR_IRREGULAR,
    "91": NifEntityType.CONDOMINIUM_OR_IRREGULAR,
    "98": NifEntityType.NON_RESIDENT_NO_ESTABLISHMENT,
    "99": NifEntityType.CIVIL_SOCIETY,
}

_WEIGHTS = (9, 8, 7, 6, 5, 4, 3, 2)


def normalize_nif(value: str) -> str:
    """Strip spaces, dots and an optional ``PT`` country prefix."""
    cleaned = value.strip().upper().replace(" ", "").replace(".", "").replace("-", "")
    if cleaned.startswith("PT"):
        cleaned = cleaned[2:]
    return cleaned


def check_digit(body: str) -> int:
    """Mod-11 check digit for the first eight digits of a NIF."""
    if len(body) != 8 or not body.isdigit():
        raise ValueError(f"NIF body must be 8 digits, got {body!r}")
    remainder = sum(int(d) * w for d, w in zip(body, _WEIGHTS, strict=True)) % 11
    return 0 if remainder < 2 else 11 - remainder


def nif_entity_type(nif: str) -> NifEntityType | None:
    """Entity type implied by the NIF prefix, or ``None`` if the prefix is not assigned."""
    nif = normalize_nif(nif)
    if len(nif) < 2:
        return None
    return _PREFIXES.get(nif[:2]) or _PREFIXES.get(nif[:1])


def has_valid_checksum(nif: str) -> bool:
    nif = normalize_nif(nif)
    return len(nif) == 9 and nif.isdigit() and int(nif[8]) == check_digit(nif[:8])


def is_valid_nif(nif: str, *, check_prefix: bool = True) -> bool:
    """True when ``nif`` has 9 digits, a correct check digit and (optionally) a known prefix."""
    if not has_valid_checksum(nif):
        return False
    return not check_prefix or nif_entity_type(nif) is not None


def generate_nif(prefix: str = "5", rng: random.Random | None = None) -> str:
    """Generate a random valid NIF starting with ``prefix`` (used by tests and the generator)."""
    if not prefix.isdigit() or not 1 <= len(prefix) <= 8:
        raise ValueError(f"invalid prefix {prefix!r}")
    rng = rng or random.Random()
    body = prefix + "".join(str(rng.randint(0, 9)) for _ in range(8 - len(prefix)))
    return body + str(check_digit(body))
