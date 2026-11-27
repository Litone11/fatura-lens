"""Side effects triggered by invoice state changes (filled in by the export/webhook layer)."""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def on_invoice_approved(invoice_id: int) -> None:
    """Called after an invoice becomes approved (automatically or by a reviewer)."""
    log.info("invoice %s approved", invoice_id)
