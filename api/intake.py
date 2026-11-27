"""Accept an uploaded file: check it, store it once, create the invoice row.

Shared by the REST API and the website so both treat uploads the same way.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from core.documents import UnsupportedDocumentError, media_type, sha256_hex
from core.settings import get_settings
from core.storage import Storage
from db import repository
from db.models import Invoice


class IntakeError(ValueError):
    """The file cannot be accepted. ``kind`` is ``too_large`` or ``unsupported``."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Intake:
    invoice: Invoice
    already_uploaded: bool


def max_upload_bytes() -> int:
    return get_settings().max_upload_mb * 1024 * 1024


def ingest(session: Session, storage: Storage, filename: str | None, data: bytes) -> Intake:
    """Store a new document (or find the identical one already stored). Flushes, no commit."""
    if len(data) > max_upload_bytes():
        raise IntakeError("too_large", "file too large")
    try:
        kind = media_type(data)
    except UnsupportedDocumentError as exc:
        raise IntakeError("unsupported", str(exc)) from exc
    sha = sha256_hex(data)
    existing = repository.find_by_sha(session, sha)
    if existing is not None:
        return Intake(existing, already_uploaded=True)
    invoice = Invoice(
        source_file=storage.save(data, kind),
        original_filename=(filename or "")[:255] or None,
        media_type=kind,
        file_sha256=sha,
    )
    session.add(invoice)
    session.flush()
    return Intake(invoice, already_uploaded=False)
