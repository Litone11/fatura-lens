"""Validation engine: runs a list of small rules and decides auto-approval (fail closed)."""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from core.anomalies import SupplierHistory
from core.duplicates import DuplicateMatch
from core.extraction.normalize import NormalizedInvoice
from core.qr.parser import QRParseError, parse_qr
from core.qr.schema import FiscalQR
from core.settings import get_settings
from core.validation.types import CheckResult, Severity
from core.vat import VatTable, get_vat_table


class DuplicatePolicy(BaseModel):
    window_days: int = 7
    name_threshold: float = 90


class AnomalyPolicy(BaseModel):
    min_history: int = 10
    z_threshold: float = 3.5
    min_log_spread: float = 0.10


class ValidationPolicy(BaseModel):
    blocking_severities: set[Severity] = Field(
        default_factory=lambda: {Severity.ERROR, Severity.WARNING}
    )
    tolerance: Decimal = Decimal("0.01")
    sum_tolerance_per_item: Decimal = Decimal("0.01")
    duplicates: DuplicatePolicy = Field(default_factory=DuplicatePolicy)
    anomalies: AnomalyPolicy = Field(default_factory=AnomalyPolicy)
    severity_overrides: dict[str, Severity] = Field(default_factory=dict)

    def sum_tolerance(self, items: int) -> Decimal:
        return self.tolerance + self.sum_tolerance_per_item * max(items, 1)


def load_policy(path: Path) -> ValidationPolicy:
    return ValidationPolicy.model_validate(yaml.safe_load(path.read_text()) or {})


@functools.cache
def get_policy() -> ValidationPolicy:
    return load_policy(get_settings().validation_config)


@dataclass
class ValidationContext:
    qr_payload: str | None
    qr: FiscalQR | None
    qr_error: QRParseError | None
    extracted: NormalizedInvoice | None
    today: date
    vat: VatTable = field(default_factory=get_vat_table)
    policy: ValidationPolicy = field(default_factory=ValidationPolicy)
    supplier_history: SupplierHistory | None = None
    duplicates: list[DuplicateMatch] = field(default_factory=list)
    document_text: str | None = None  # parsed text the LLM read (for grounding checks)

    @property
    def line_count(self) -> int:
        return len(self.extracted.lines) if self.extracted else 0


def make_context(
    qr_payload: str | None,
    extracted: NormalizedInvoice | None,
    *,
    today: date | None = None,
    policy: ValidationPolicy | None = None,
    vat: VatTable | None = None,
    supplier_history: SupplierHistory | None = None,
    duplicates: list[DuplicateMatch] | None = None,
    document_text: str | None = None,
) -> ValidationContext:
    """Build a context, parsing the QR payload (a parse failure is recorded, not raised)."""
    qr: FiscalQR | None = None
    qr_error: QRParseError | None = None
    if qr_payload is not None:
        try:
            qr = parse_qr(qr_payload)
        except QRParseError as exc:
            qr_error = exc
    return ValidationContext(
        qr_payload=qr_payload,
        qr=qr,
        qr_error=qr_error,
        extracted=extracted,
        today=today or date.today(),
        vat=vat or get_vat_table(),
        policy=policy or get_policy(),
        supplier_history=supplier_history,
        duplicates=duplicates or [],
        document_text=document_text,
    )


Rule = Callable[[ValidationContext], Iterable[CheckResult]]


@dataclass
class ValidationReport:
    results: list[CheckResult]
    blocking_severities: set[Severity]

    @property
    def failures(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed]

    @property
    def blocking_failures(self) -> list[CheckResult]:
        return [r for r in self.failures if r.severity in self.blocking_severities]

    @property
    def auto_approve(self) -> bool:
        return not self.blocking_failures

    @property
    def exact_duplicate(self) -> bool:
        return any(r.check_name == "duplicate.exact" and not r.passed for r in self.results)

    def summary(self) -> str:
        if self.auto_approve:
            return "all blocking checks passed"
        return "; ".join(
            f"{r.check_name}: {r.message or f'expected {r.expected}, got {r.actual}'}"
            for r in self.blocking_failures
        )


def run_validation(ctx: ValidationContext, rules: Iterable[Rule] | None = None) -> ValidationReport:
    from core.validation.rules import DEFAULT_RULES

    overrides = ctx.policy.severity_overrides
    results: list[CheckResult] = []
    for rule in rules if rules is not None else DEFAULT_RULES:
        for result in rule(ctx):
            if result.check_name in overrides:
                result = replace(result, severity=overrides[result.check_name])
            results.append(result)
    return ValidationReport(results, set(ctx.policy.blocking_severities))


Decision = Literal["duplicate", "auto_approved", "needs_review"]


def decide(report: ValidationReport, duplicates: list[DuplicateMatch]) -> Decision:
    """Final routing of a processed document (shared by the pipeline and the evaluation)."""
    if any(d.exact for d in duplicates):
        return "duplicate"
    return "auto_approved" if report.auto_approve else "needs_review"
