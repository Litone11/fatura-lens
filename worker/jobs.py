"""RQ job entry points."""

from __future__ import annotations

import logging
from typing import Any

from rq import Callback, Retry
from rq.job import Job

from db.models import Invoice, InvoiceStatus
from db.session import session_scope
from worker.pipeline import process_invoice
from worker.queue import get_queue

log = logging.getLogger(__name__)

JOB_TIMEOUT = 600
RETRY = Retry(max=3, interval=[10, 60, 300])


def process_invoice_job(invoice_id: int) -> str:
    with session_scope() as session:
        return process_invoice(session, invoice_id).value


def mark_failed(job: Job, connection: Any, exc_type: Any, exc_value: Any, tb: Any) -> None:
    """RQ failure callback (after retries are exhausted)."""
    invoice_id = job.args[0] if job.args else None
    if invoice_id is None:
        return
    with session_scope() as session:
        invoice = session.get(Invoice, invoice_id)
        if invoice is not None and invoice.status in (
            InvoiceStatus.PENDING,
            InvoiceStatus.PROCESSING,
        ):
            invoice.status = InvoiceStatus.FAILED
            invoice.error = f"{getattr(exc_type, '__name__', exc_type)}: {exc_value}"


def enqueue_processing(invoice_id: int) -> Job:
    return get_queue().enqueue(
        process_invoice_job,
        invoice_id,
        job_id=f"invoice-{invoice_id}-{_nonce()}",
        job_timeout=JOB_TIMEOUT,
        retry=RETRY,
        on_failure=Callback(mark_failed),
    )


def _nonce() -> str:
    import secrets

    return secrets.token_hex(4)
