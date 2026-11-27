"""Upload, list, inspect and reprocess invoices."""

from __future__ import annotations

import io
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from api.deps import Enqueue, get_enqueue, get_storage
from api.schemas import InvoiceDetail, InvoiceList, InvoiceSummary, TextBoxOut, UploadResult
from core.documents import (
    UnsupportedDocumentError,
    load_page_images,
    media_type,
    page_count,
    sha256_hex,
)
from core.qr.parser import QRParseError, parse_qr
from core.settings import get_settings
from core.storage import Storage
from db import repository
from db.models import Invoice, InvoiceStatus, Severity, Supplier, ValidationResult
from db.session import get_session

router = APIRouter(prefix="/invoices", tags=["invoices"])

SessionDep = Annotated[Session, Depends(get_session)]
StorageDep = Annotated[Storage, Depends(get_storage)]
EnqueueDep = Annotated[Enqueue, Depends(get_enqueue)]


def _failed_counts(session: Session, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    rows = session.execute(
        select(ValidationResult.invoice_id, func.count())
        .where(
            ValidationResult.invoice_id.in_(ids),
            ValidationResult.passed.is_(False),
            ValidationResult.severity != Severity.INFO,
        )
        .group_by(ValidationResult.invoice_id)
    ).all()
    return dict(rows)


def blocking_failures(invoice: Invoice) -> int:
    """Failed checks that block auto-approval (informational flags are not counted)."""
    return sum(
        1 for r in invoice.validation_results if not r.passed and r.severity != Severity.INFO
    )


def summary(invoice: Invoice, failed: int = 0) -> InvoiceSummary:
    return InvoiceSummary(
        id=invoice.id,
        status=invoice.status,
        original_filename=invoice.original_filename,
        supplier_nif=invoice.supplier.nif if invoice.supplier else None,
        supplier_name=invoice.supplier.name if invoice.supplier else None,
        doc_number=invoice.doc_number,
        issue_date=invoice.issue_date,
        gross_total=invoice.gross_total,
        failed_checks=failed,
        created_at=invoice.created_at,
        processed_at=invoice.processed_at,
    )


def _qr(invoice: Invoice) -> tuple[dict[str, Any] | None, str | None]:
    if not invoice.qr_payload:
        return None, None
    try:
        return parse_qr(invoice.qr_payload).model_dump(mode="json"), None
    except QRParseError as exc:
        return None, str(exc)


def detail(invoice: Invoice, storage: Storage | None = None) -> InvoiceDetail:
    qr, qr_error = _qr(invoice)
    failed = blocking_failures(invoice)
    pages = None
    if storage is not None:
        try:
            pages = page_count(storage.read(invoice.source_file))
        except (OSError, ValueError):
            pages = None
    base = summary(invoice, failed).model_dump()
    return InvoiceDetail.model_validate(
        {
            **base,
            "buyer_nif": invoice.buyer_nif,
            "atcud": invoice.atcud,
            "doc_type": invoice.doc_type,
            "due_date": invoice.due_date,
            "currency": invoice.currency,
            "net_total": invoice.net_total,
            "tax_total": invoice.tax_total,
            "media_type": invoice.media_type,
            "page_count": pages,
            "supplier": invoice.supplier,
            "qr": qr,
            "qr_error": qr_error,
            "extraction": invoice.extraction,
            "corrections": invoice.corrections,
            "duplicate_of_id": invoice.duplicate_of_id,
            "parser": invoice.parser,
            "llm_provider": invoice.llm_provider,
            "llm_model": invoice.llm_model,
            "llm_input_tokens": invoice.llm_input_tokens,
            "llm_output_tokens": invoice.llm_output_tokens,
            "llm_cost": invoice.llm_cost,
            "processing_ms": invoice.processing_ms,
            "error": invoice.error,
            "lines": invoice.lines,
            "vat_breakdown": invoice.vat_breakdown,
            "validation_results": sorted(
                invoice.validation_results, key=lambda r: (r.passed, r.check_name)
            ),
            "review_tasks": invoice.review_tasks,
        }
    )


def load_or_404(session: Session, invoice_id: int) -> Invoice:
    invoice = repository.get_invoice(session, invoice_id)
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"invoice {invoice_id} not found")
    return invoice


@router.post("", response_model=list[UploadResult], status_code=status.HTTP_202_ACCEPTED)
async def upload_invoices(
    session: SessionDep,
    storage: StorageDep,
    enqueue: EnqueueDep,
    files: Annotated[list[UploadFile], File(description="PDF or image files")],
) -> list[UploadResult]:
    limit = get_settings().max_upload_mb * 1024 * 1024
    results: list[UploadResult] = []
    to_enqueue: list[int] = []
    for upload in files:
        data = await upload.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"{upload.filename}: file too large"
            )
        try:
            kind = media_type(data)
        except UnsupportedDocumentError as exc:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"{upload.filename}: {exc}"
            ) from exc
        sha = sha256_hex(data)
        existing = repository.find_by_sha(session, sha)
        if existing is not None:
            results.append(
                UploadResult(
                    id=existing.id,
                    filename=upload.filename,
                    status=existing.status,
                    already_uploaded=True,
                )
            )
            continue
        invoice = Invoice(
            source_file=storage.save(data, kind),
            original_filename=(upload.filename or "")[:255] or None,
            media_type=kind,
            file_sha256=sha,
        )
        session.add(invoice)
        session.flush()
        to_enqueue.append(invoice.id)
        results.append(UploadResult(id=invoice.id, filename=upload.filename, status=invoice.status))
    session.commit()
    for invoice_id in to_enqueue:
        enqueue(invoice_id)
    return results


@router.get("", response_model=InvoiceList)
def list_invoices(
    session: SessionDep,
    status_: Annotated[list[InvoiceStatus] | None, Query(alias="status")] = None,
    supplier_nif: str | None = None,
    q: Annotated[str | None, Query(description="search supplier name / number")] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> InvoiceList:
    query = select(Invoice).outerjoin(Supplier, Invoice.supplier_id == Supplier.id)
    if status_:
        query = query.where(Invoice.status.in_(status_))
    if supplier_nif:
        query = query.where(Supplier.nif == supplier_nif)
    if q:
        like = f"%{q}%"
        query = query.where(
            Supplier.name.ilike(like)
            | Invoice.doc_number.ilike(like)
            | Invoice.original_filename.ilike(like)
        )
    if date_from:
        query = query.where(Invoice.issue_date >= date_from)
    if date_to:
        query = query.where(Invoice.issue_date <= date_to)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    invoices = session.scalars(
        query.options(selectinload(Invoice.supplier))
        .order_by(Invoice.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    failed = _failed_counts(session, [i.id for i in invoices])
    return InvoiceList(total=total, items=[summary(i, failed.get(i.id, 0)) for i in invoices])


@router.get("/{invoice_id}", response_model=InvoiceDetail)
def get_invoice(invoice_id: int, session: SessionDep, storage: StorageDep) -> InvoiceDetail:
    return detail(load_or_404(session, invoice_id), storage)


@router.get("/{invoice_id}/file")
def get_file(invoice_id: int, session: SessionDep, storage: StorageDep) -> Response:
    invoice = load_or_404(session, invoice_id)
    filename = invoice.original_filename or invoice.source_file
    return Response(
        storage.read(invoice.source_file),
        media_type=invoice.media_type or "application/octet-stream",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.get("/{invoice_id}/pages/{page}", responses={200: {"content": {"image/png": {}}}})
def get_page(
    invoice_id: int,
    page: int,
    session: SessionDep,
    storage: StorageDep,
    dpi: Annotated[int, Query(ge=50, le=200)] = 110,
) -> Response:
    invoice = load_or_404(session, invoice_id)
    images = load_page_images(storage.read(invoice.source_file), dpi=dpi, max_pages=page)
    if page < 1 or page > len(images):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"page {page} not found")
    buf = io.BytesIO()
    images[page - 1].save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png")


@router.get("/{invoice_id}/boxes", response_model=list[TextBoxOut])
def get_boxes(invoice_id: int, session: SessionDep) -> list[TextBoxOut]:
    invoice = load_or_404(session, invoice_id)
    return [TextBoxOut.model_validate(b) for b in invoice.text_boxes or []]


@router.post("/{invoice_id}/reprocess", response_model=UploadResult, status_code=202)
def reprocess(invoice_id: int, session: SessionDep, enqueue: EnqueueDep) -> UploadResult:
    invoice = load_or_404(session, invoice_id)
    if invoice.status in (InvoiceStatus.APPROVED, InvoiceStatus.REJECTED):
        raise HTTPException(status.HTTP_409_CONFLICT, "invoice already reviewed")
    invoice.status = InvoiceStatus.PENDING
    session.commit()
    enqueue(invoice.id)
    return UploadResult(id=invoice.id, filename=invoice.original_filename, status=invoice.status)
