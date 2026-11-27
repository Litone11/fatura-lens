"""API request/response models."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from db.models import InvoiceStatus, ReviewResolution, Severity


class _ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SupplierOut(_ORM):
    id: int
    nif: str
    name: str | None
    address: str | None


class LineOut(_ORM):
    position: int
    description: str
    quantity: Decimal | None
    unit: str | None
    unit_price: Decimal | None
    discount: Decimal | None
    vat_rate: Decimal | None
    line_total: Decimal | None


class VatOut(_ORM):
    fiscal_region: str
    rate_type: str
    taxable_base: Decimal
    vat_amount: Decimal
    source: str


class ValidationOut(_ORM):
    check_name: str
    passed: bool
    severity: Severity
    expected: str | None
    actual: str | None
    field: str | None
    message: str | None


class ReviewTaskOut(_ORM):
    id: int
    reason: str
    assigned_to: str | None
    created_at: datetime
    resolved_at: datetime | None
    resolution: ReviewResolution | None
    notes: str | None


class InvoiceSummary(BaseModel):
    id: int
    status: InvoiceStatus
    original_filename: str | None
    supplier_nif: str | None
    supplier_name: str | None
    doc_number: str | None
    issue_date: date | None
    gross_total: Decimal | None
    failed_checks: int = Field(description="failed checks that block auto-approval")
    created_at: datetime
    processed_at: datetime | None


class InvoiceList(BaseModel):
    total: int
    items: list[InvoiceSummary]


class InvoiceDetail(InvoiceSummary):
    buyer_nif: str | None
    atcud: str | None
    doc_type: str | None
    due_date: date | None
    currency: str
    net_total: Decimal | None
    tax_total: Decimal | None
    media_type: str | None
    page_count: int | None = None
    supplier: SupplierOut | None
    qr: dict[str, Any] | None
    qr_error: str | None
    extraction: dict[str, Any] | None
    corrections: dict[str, Any] | None
    duplicate_of_id: int | None
    parser: str | None
    llm_provider: str | None
    llm_model: str | None
    llm_input_tokens: int | None
    llm_output_tokens: int | None
    llm_cost: Decimal | None
    processing_ms: int | None
    error: str | None
    lines: list[LineOut]
    vat_breakdown: list[VatOut]
    validation_results: list[ValidationOut]
    review_tasks: list[ReviewTaskOut]


class TextBoxOut(BaseModel):
    page: int
    text: str
    left: float
    top: float
    right: float
    bottom: float


class UploadResult(BaseModel):
    id: int
    filename: str | None
    status: InvoiceStatus
    already_uploaded: bool = False


class ReviewRequest(BaseModel):
    action: Literal["approve", "reject"]
    corrections: dict[str, str | float | None] = Field(default_factory=dict)
    notes: str | None = None
    reviewer: str | None = None


class Stats(BaseModel):
    total: int
    by_status: dict[str, int]
    auto_approval_rate: float | None
    total_llm_cost: Decimal
    avg_processing_ms: float | None
