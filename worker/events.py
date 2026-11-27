"""Side effects triggered by invoice state changes."""

from __future__ import annotations

import logging

from core.settings import get_settings

log = logging.getLogger(__name__)


def on_invoice_approved(invoice_id: int) -> None:
    """Called after an invoice becomes approved (automatically or by a reviewer)."""
    log.info("invoice %s approved", invoice_id)
    if not get_settings().webhook_url:
        return
    from worker.webhooks import enqueue_webhook

    try:
        enqueue_webhook(invoice_id)
    except Exception:  # never fail the approval because the queue is unavailable
        log.exception("could not enqueue webhook for invoice %s", invoice_id)
