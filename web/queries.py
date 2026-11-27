"""Read-only queries behind the website pages."""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from db.models import Invoice, InvoiceStatus, Severity, ValidationResult

log = logging.getLogger(__name__)

QUEUE_STATUSES = (InvoiceStatus.NEEDS_REVIEW, InvoiceStatus.DUPLICATE)
APPROVED = (InvoiceStatus.AUTO_APPROVED, InvoiceStatus.APPROVED)


# ------------------------------------------------------------------ review queue


def queue_ids(db: Session) -> list[int]:
    return list(
        db.scalars(
            select(Invoice.id)
            .where(Invoice.status.in_(QUEUE_STATUSES))
            .order_by(Invoice.created_at, Invoice.id)
        )
    )


def queue_count(db: Session) -> int:
    return (
        db.scalar(
            select(func.count()).select_from(Invoice).where(Invoice.status.in_(QUEUE_STATUSES))
        )
        or 0
    )


def next_in_queue(db: Session, after: int | None = None) -> int | None:
    """The invoice to review after ``after``: the next one in the queue, wrapping around."""
    ids = queue_ids(db)
    if not ids:
        return None
    if after is None:
        return ids[0]
    if after in ids:
        return ids[(ids.index(after) + 1) % len(ids)]
    return next((i for i in ids if i > after), ids[0])


@dataclass(frozen=True)
class QueueItem:
    invoice: Invoice
    problems: list[str]  # failed blocking check names


def queue_items(db: Session, limit: int | None = None) -> list[QueueItem]:
    query = (
        select(Invoice)
        .where(Invoice.status.in_(QUEUE_STATUSES))
        .options(selectinload(Invoice.supplier), selectinload(Invoice.validation_results))
        .order_by(Invoice.created_at, Invoice.id)
    )
    if limit is not None:
        query = query.limit(limit)
    return [
        QueueItem(
            invoice,
            sorted(
                r.check_name
                for r in invoice.validation_results
                if not r.passed and r.severity != Severity.INFO
            ),
        )
        for invoice in db.scalars(query)
    ]


# ------------------------------------------------------------------ processing status


def worker_online() -> bool | None:
    """Whether a worker is listening on the queue (None when Redis cannot be reached)."""
    try:
        from rq import Worker

        from worker.queue import get_queue, get_redis

        return bool(Worker.count(connection=get_redis(), queue=get_queue()) > 0)
    except Exception:
        log.warning("could not check the worker status", exc_info=True)
        return None


# ------------------------------------------------------------------ dashboard


def approved_value(db: Session) -> Decimal:
    value = db.scalar(
        select(func.coalesce(func.sum(Invoice.gross_total), 0)).where(Invoice.status.in_(APPROVED))
    )
    return Decimal(value or 0)


@dataclass(frozen=True)
class Day:
    day: date
    automatic: int  # approved with no one touching them
    reviewed: int  # decided by a person (approved or rejected)
    waiting: int  # still in the review queue
    other: int  # failed, pending, processing

    @property
    def total(self) -> int:
        return self.automatic + self.reviewed + self.waiting + self.other


def daily_activity(db: Session, days: int = 30, today: date | None = None) -> list[Day]:
    """Invoices received per day over the last ``days`` days, by where they ended up."""
    today = today or datetime.now(UTC).date()
    start = today - timedelta(days=days - 1)
    received = func.date(Invoice.created_at)
    rows = db.execute(
        select(received, Invoice.status, func.count())
        .where(Invoice.created_at >= datetime.combine(start, datetime.min.time(), UTC))
        .group_by(received, Invoice.status)
    ).all()
    counts: dict[date, Counter[str]] = {}
    for day, status, count in rows:
        key = day if isinstance(day, date) else date.fromisoformat(str(day))
        counts.setdefault(key, Counter())[str(status)] += count
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        c = counts.get(day, Counter())
        result.append(
            Day(
                day,
                automatic=c["auto_approved"],
                reviewed=c["approved"] + c["rejected"],
                waiting=c["needs_review"] + c["duplicate"],
                other=c["failed"] + c["pending"] + c["processing"],
            )
        )
    return result


def _family(check_name: str) -> str:
    """Group per-line / per-rate checks: "arith.line_amount[3]" -> "arith.line_amount"."""
    name = re.sub(r"\[\d+\]$", "", check_name)
    return "qr.vat_rate" if name.startswith("qr.vat_rate.") else name


def top_failures(db: Session, days: int = 30, limit: int = 5) -> list[tuple[str, int]]:
    """Checks that sent the most invoices to review recently (one count per invoice)."""
    since = datetime.now(UTC) - timedelta(days=days)
    rows = db.execute(
        select(ValidationResult.invoice_id, ValidationResult.check_name).where(
            ValidationResult.passed.is_(False),
            ValidationResult.severity != Severity.INFO,
            ValidationResult.created_at >= since,
        )
    ).all()
    per_invoice = {(invoice_id, _family(name)) for invoice_id, name in rows}
    return Counter(name for _, name in per_invoice).most_common(limit)
