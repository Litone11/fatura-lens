"""CSV / JSON export of processed invoices (for ERP import)."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from db.models import Invoice, InvoiceStatus
from db.serializers import CSV_HEADER, CSV_LINE_HEADER, invoice_csv_row, invoice_to_dict
from db.session import get_session

router = APIRouter(prefix="/export", tags=["export"])
SessionDep = Annotated[Session, Depends(get_session)]
DEFAULT_STATUSES = [InvoiceStatus.AUTO_APPROVED, InvoiceStatus.APPROVED]


def _load(
    session: Session,
    statuses: list[InvoiceStatus] | None,
    date_from: date | None,
    date_to: date | None,
) -> list[dict[str, Any]]:
    query = (
        select(Invoice)
        .where(Invoice.status.in_(statuses or DEFAULT_STATUSES))
        .options(
            selectinload(Invoice.supplier),
            selectinload(Invoice.lines),
            selectinload(Invoice.vat_breakdown),
        )
        .order_by(Invoice.issue_date, Invoice.id)
    )
    if date_from:
        query = query.where(Invoice.issue_date >= date_from)
    if date_to:
        query = query.where(Invoice.issue_date <= date_to)
    return [invoice_to_dict(i) for i in session.scalars(query)]


StatusQuery = Annotated[list[InvoiceStatus] | None, Query(alias="status")]


@router.get(".json")
def export_json(
    session: SessionDep,
    status_: StatusQuery = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict[str, Any]]:
    return _load(session, status_, date_from, date_to)


@router.get(".csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def export_csv(
    session: SessionDep,
    status_: StatusQuery = None,
    date_from: date | None = None,
    date_to: date | None = None,
    lines: Annotated[bool, Query(description="one row per invoice line")] = False,
    sep: Annotated[Literal[",", ";"], Query(description="field separator")] = ",",
) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=sep)
    writer.writerow(CSV_HEADER + (CSV_LINE_HEADER if lines else []))
    for data in _load(session, status_, date_from, date_to):
        row = invoice_csv_row(data)
        if not lines:
            writer.writerow(row)
            continue
        for ln in data["lines"] or [None]:
            line_values = (
                [
                    ln["position"],
                    ln["description"],
                    ln["quantity"],
                    ln["unit"],
                    ln["unit_price"],
                    ln["discount"],
                    ln["vat_rate"],
                    ln["line_total"],
                ]
                if ln
                else [None] * len(CSV_LINE_HEADER)
            )
            writer.writerow(row + line_values)
    return Response(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="faturalens-export.csv"'},
    )
