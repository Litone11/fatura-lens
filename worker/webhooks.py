"""ERP webhook: POST each approved invoice, signed with HMAC-SHA256, retried with backoff."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
from rq import Retry
from sqlalchemy.orm import Session

from core.settings import Settings, get_settings
from db import repository
from db.models import WebhookDelivery
from db.serializers import invoice_to_dict
from db.session import session_scope

log = logging.getLogger(__name__)

EVENT_APPROVED = "invoice.approved"
SIGNATURE_HEADER = "X-FaturaLens-Signature"
RETRY = Retry(max=5, interval=[10, 30, 120, 600, 1800])


class WebhookError(RuntimeError):
    pass


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def build_payload(invoice_data: dict[str, Any], event: str, delivery_id: str) -> bytes:
    payload = {"event": event, "delivery_id": delivery_id, "invoice": invoice_data}
    return json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()


@contextmanager
def _session(session: Session | None) -> Iterator[Session]:
    if session is not None:
        yield session
        session.flush()
    else:
        with session_scope() as new:
            yield new


def deliver(
    invoice_id: int,
    event: str = EVENT_APPROVED,
    *,
    settings: Settings | None = None,
    client: httpx.Client | None = None,
    attempt: int = 1,
    session: Session | None = None,
) -> int:
    """Send one webhook; records the attempt and raises on failure (so RQ retries)."""
    settings = settings or get_settings()
    if not settings.webhook_url:
        return 0
    delivery_id = str(uuid.uuid4())
    with _session(session) as db:
        invoice = repository.get_invoice(db, invoice_id)
        if invoice is None:
            raise WebhookError(f"invoice {invoice_id} not found")
        body = build_payload(invoice_to_dict(invoice), event, delivery_id)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "FaturaLens-Webhook/1.0",
        "X-FaturaLens-Event": event,
        "X-FaturaLens-Delivery": delivery_id,
    }
    if settings.webhook_secret:
        headers[SIGNATURE_HEADER] = sign(body, settings.webhook_secret.get_secret_value())

    status_code: int | None = None
    error: str | None = None
    owns_client = client is None
    http = client or httpx.Client(timeout=10)
    try:
        response = http.post(settings.webhook_url, content=body, headers=headers)
        status_code = response.status_code
        if not response.is_success:
            error = f"HTTP {status_code}: {response.text[:200]}"
    except httpx.HTTPError as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        if owns_client:
            http.close()

    with _session(session) as db:
        db.add(
            WebhookDelivery(
                invoice_id=invoice_id,
                event=event,
                url=settings.webhook_url,
                delivery_id=delivery_id,
                attempt=attempt,
                success=error is None,
                status_code=status_code,
                error=error,
            )
        )
    if error:
        raise WebhookError(error)
    log.info("webhook %s delivered for invoice %s", event, invoice_id)
    return status_code or 0


def deliver_job(invoice_id: int, event: str = EVENT_APPROVED) -> int:
    from rq import get_current_job

    job = get_current_job()
    attempt = 1
    if job is not None and job.retries_left is not None:
        attempt = RETRY.max - job.retries_left + 1
    return deliver(invoice_id, event, attempt=attempt)


def enqueue_webhook(invoice_id: int, event: str = EVENT_APPROVED) -> None:
    from worker.queue import get_queue

    get_queue().enqueue(deliver_job, invoice_id, event, retry=RETRY, job_timeout=60)
