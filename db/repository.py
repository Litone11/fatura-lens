"""Database queries used by the pipeline and the API."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from core.anomalies import SupplierHistory
from core.duplicates import DocumentKey
from db.models import Invoice, InvoiceStatus, Supplier

APPROVED_STATUSES = (InvoiceStatus.AUTO_APPROVED, InvoiceStatus.APPROVED)
IGNORED_FOR_DUPLICATES = (InvoiceStatus.FAILED, InvoiceStatus.REJECTED, InvoiceStatus.PENDING)


def find_by_sha(session: Session, sha256: str) -> Invoice | None:
    return session.scalars(
        select(Invoice).where(Invoice.file_sha256 == sha256).order_by(Invoice.id).limit(1)
    ).first()


def get_invoice(session: Session, invoice_id: int) -> Invoice | None:
    return session.scalars(
        select(Invoice)
        .where(Invoice.id == invoice_id)
        .options(
            selectinload(Invoice.supplier),
            selectinload(Invoice.lines),
            selectinload(Invoice.vat_breakdown),
            selectinload(Invoice.validation_results),
            selectinload(Invoice.review_tasks),
        )
    ).first()


def upsert_supplier(session: Session, nif: str, name: str | None, address: str | None) -> Supplier:
    supplier = session.scalars(select(Supplier).where(Supplier.nif == nif)).first()
    if supplier is None:
        supplier = Supplier(nif=nif, name=name, address=address)
        session.add(supplier)
        session.flush()
    else:
        supplier.name = supplier.name or name
        supplier.address = supplier.address or address
    return supplier


def supplier_history(session: Session, nif: str, exclude_invoice_id: int) -> SupplierHistory:
    """Whether the supplier was seen before, and its previously approved gross totals."""
    rows = session.execute(
        select(Invoice.gross_total, Invoice.status)
        .join(Supplier, Invoice.supplier_id == Supplier.id)
        .where(Supplier.nif == nif, Invoice.id != exclude_invoice_id)
        .where(Invoice.status.not_in((InvoiceStatus.PENDING, InvoiceStatus.FAILED)))
    ).all()
    totals = [total for total, status in rows if status in APPROVED_STATUSES and total is not None]
    return SupplierHistory(known=bool(rows), gross_totals=totals)


def _key(invoice: Invoice) -> DocumentKey:
    return DocumentKey(
        invoice_id=invoice.id,
        file_sha256=invoice.file_sha256,
        supplier_nif=invoice.supplier.nif if invoice.supplier else None,
        supplier_name=invoice.supplier.name if invoice.supplier else None,
        atcud=invoice.atcud,
        doc_number=invoice.doc_number,
        gross_total=invoice.gross_total,
        issue_date=invoice.issue_date,
    )


def duplicate_candidates(session: Session, key: DocumentKey, window_days: int) -> list[DocumentKey]:
    """Narrow the search with SQL; the matching itself is done by ``core.duplicates``."""
    conditions = [Invoice.file_sha256 == key.file_sha256]
    if key.supplier_nif and (key.atcud or key.doc_number):
        same_doc = or_(
            and_(Invoice.atcud.is_not(None), Invoice.atcud == key.atcud),
            and_(Invoice.doc_number.is_not(None), Invoice.doc_number == key.doc_number),
        )
        conditions.append(and_(Supplier.nif == key.supplier_nif, same_doc))
    if key.gross_total is not None and key.issue_date is not None:
        window = timedelta(days=window_days)
        conditions.append(
            and_(
                func.abs(Invoice.gross_total - key.gross_total) <= Decimal("0.01"),
                Invoice.issue_date.between(key.issue_date - window, key.issue_date + window),
            )
        )
    query: Select[Invoice] = (
        select(Invoice)
        .outerjoin(Supplier, Invoice.supplier_id == Supplier.id)
        .options(selectinload(Invoice.supplier))
        .where(or_(*conditions))
        .where(Invoice.status.not_in(IGNORED_FOR_DUPLICATES))
    )
    if key.invoice_id is not None:
        query = query.where(Invoice.id != key.invoice_id)
    return [_key(inv) for inv in session.scalars(query).unique()]
