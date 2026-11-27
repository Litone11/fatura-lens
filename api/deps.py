"""Shared FastAPI dependencies."""

from __future__ import annotations

import hmac
from collections.abc import Callable

from fastapi import Header, HTTPException, status

from core.settings import get_settings
from core.storage import Storage

Enqueue = Callable[[int], None]


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = get_settings().api_key
    if expected is None:
        return
    if x_api_key is None or not hmac.compare_digest(x_api_key, expected.get_secret_value()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or missing X-API-Key")


def get_storage() -> Storage:
    return Storage()


def get_enqueue() -> Enqueue:
    from worker.jobs import enqueue_processing

    def enqueue(invoice_id: int) -> None:
        enqueue_processing(invoice_id)

    return enqueue
