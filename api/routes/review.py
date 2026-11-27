"""Human review queue and decisions."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from api.deps import get_storage
from api.routes.invoices import blocking_failures, detail, load_or_404, summary
from api.schemas import InvoiceDetail, InvoiceSummary, ReviewRequest
from core.nif import normalize_nif
from core.storage import Storage
from db import repository
from db.models import Invoice, InvoiceStatus, ReviewResolution, ReviewTask
from db.session import get_session
from worker.events import on_invoice_approved

router = APIRouter(tags=["review"])
SessionDep = Annotated[Session, Depends(get_session)]

REVIEWABLE = (InvoiceStatus.NEEDS_REVIEW, InvoiceStatus.DUPLICATE, InvoiceStatus.AUTO_APPROVED)
_TEXT_FIELDS = {"buyer_nif", "doc_number", "atcud", "doc_type"}
_DATE_FIELDS = {"issue_date", "due_date"}
_MONEY_FIELDS = {"net_total", "tax_total", "gross_total"}
CORRECTABLE = _TEXT_FIELDS | _DATE_FIELDS | _MONEY_FIELDS | {"supplier_nif", "supplier_name"}


@router.get("/review/queue", response_model=list[InvoiceSummary])
def review_queue(
    session: SessionDep, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[InvoiceSummary]:
    invoices = session.scalars(
        select(Invoice)
        .where(Invoice.status.in_((InvoiceStatus.NEEDS_REVIEW, InvoiceStatus.DUPLICATE)))
        .options(selectinload(Invoice.supplier), selectinload(Invoice.validation_results))
        .order_by(Invoice.created_at)
        .limit(limit)
    ).all()
    return [summary(i, blocking_failures(i)) for i in invoices]


def _apply_corrections(session: Session, invoice: Invoice, corrections: dict[str, Any]) -> None:
    unknown = set(corrections) - CORRECTABLE
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"cannot correct: {', '.join(sorted(unknown))}"
        )
    for name, value in corrections.items():
        try:
            if name == "supplier_nif":
                if not value:
                    raise ValueError("supplier NIF cannot be empty")
                current = invoice.supplier
                invoice.supplier = repository.upsert_supplier(
                    session,
                    normalize_nif(str(value)),
                    current.name if current else None,
                    current.address if current else None,
                )
            elif name == "supplier_name":
                if invoice.supplier is None:
                    raise ValueError("set supplier_nif first")
                invoice.supplier.name = str(value) if value else None
            elif name in _DATE_FIELDS:
                setattr(invoice, name, date.fromisoformat(str(value)) if value else None)
            elif name in _MONEY_FIELDS:
                setattr(
                    invoice,
                    name,
                    Decimal(str(value)).quantize(Decimal("0.01")) if value is not None else None,
                )
            else:
                setattr(invoice, name, str(value) if value else None)
        except (ValueError, InvalidOperation) as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name}: {exc}") from exc


@router.post("/invoices/{invoice_id}/review", response_model=InvoiceDetail)
def review_invoice(
    invoice_id: int,
    body: ReviewRequest,
    session: SessionDep,
    storage: Annotated[Storage, Depends(get_storage)],
) -> InvoiceDetail:
    invoice = load_or_404(session, invoice_id)
    if invoice.status not in REVIEWABLE:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"invoice in status {invoice.status} cannot be reviewed"
        )
    if body.action == "approve":
        _apply_corrections(session, invoice, body.corrections)
        if body.corrections:
            invoice.corrections = {**(invoice.corrections or {}), **body.corrections}
        invoice.status = InvoiceStatus.APPROVED
        resolution = ReviewResolution.CORRECTED if body.corrections else ReviewResolution.APPROVED
    else:
        invoice.status = InvoiceStatus.REJECTED
        resolution = ReviewResolution.REJECTED

    now = datetime.now(UTC)
    open_tasks = [t for t in invoice.review_tasks if t.resolved_at is None]
    if not open_tasks:  # e.g. a person overrides an auto-approval: keep a record of who did it
        task = ReviewTask(reason="manual review")
        invoice.review_tasks.append(task)
        open_tasks = [task]
    for task in open_tasks:
        task.resolved_at = now
        task.resolution = resolution
        task.notes = body.notes
        task.assigned_to = body.reviewer
    session.commit()
    if invoice.status == InvoiceStatus.APPROVED:
        on_invoice_approved(invoice.id)
    session.expire_all()
    return detail(load_or_404(session, invoice_id), storage)
