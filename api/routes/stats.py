"""Aggregate numbers for the dashboard."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.schemas import Stats
from db.models import Invoice, InvoiceStatus
from db.session import get_session

router = APIRouter(tags=["stats"])

_DECIDED = (
    InvoiceStatus.AUTO_APPROVED,
    InvoiceStatus.NEEDS_REVIEW,
    InvoiceStatus.APPROVED,
    InvoiceStatus.REJECTED,
    InvoiceStatus.DUPLICATE,
)


@router.get("/stats", response_model=Stats)
def stats(session: Annotated[Session, Depends(get_session)]) -> Stats:
    rows = session.execute(select(Invoice.status, func.count()).group_by(Invoice.status)).all()
    by_status = {status.value: count for status, count in rows}
    decided = sum(by_status.get(s.value, 0) for s in _DECIDED)
    cost, avg_ms = session.execute(
        select(func.coalesce(func.sum(Invoice.llm_cost), 0), func.avg(Invoice.processing_ms))
    ).one()
    return Stats(
        total=sum(by_status.values()),
        by_status=by_status,
        auto_approval_rate=(
            by_status.get(InvoiceStatus.AUTO_APPROVED.value, 0) / decided if decided else None
        ),
        total_llm_cost=Decimal(cost),
        avg_processing_ms=float(avg_ms) if avg_ms is not None else None,
    )
