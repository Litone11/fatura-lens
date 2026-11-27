from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.documents import media_type, sha256_hex
from core.extraction.llm import ExtractionError, ExtractionInput, ExtractionResult
from core.storage import Storage
from db.models import Invoice, InvoiceStatus, ReviewTask, Supplier
from eval.generator.dataset import load_ground_truth
from tests.conftest import pipeline_deps
from worker.pipeline import RetryableProcessingError, process_invoice

pytestmark = pytest.mark.db


def add_invoice(session: Session, storage: Storage, path: Path) -> Invoice:
    data = path.read_bytes()
    kind = media_type(data)
    invoice = Invoice(
        source_file=storage.save(data, kind),
        original_filename=path.name,
        media_type=kind,
        file_sha256=sha256_hex(data),
    )
    session.add(invoice)
    session.flush()
    return invoice


def test_pipeline_on_synthetic_dataset(
    db_session: Session, synthetic_dir: Path, tmp_path: Path
) -> None:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    truths = load_ground_truth(synthetic_dir)
    statuses = {}
    for t in truths:
        invoice = add_invoice(db_session, deps.storage, synthetic_dir / t.file)
        statuses[t.id] = (process_invoice(db_session, invoice.id, deps), invoice.id)

    mismatches = [
        (t.id, t.injected_error, statuses[t.id][0].value)
        for t in truths
        if statuses[t.id][0].value != t.expected_status
    ]
    assert not mismatches
    expected = {t.expected_status for t in truths}
    assert {"auto_approved", "needs_review", "duplicate"} <= expected

    # duplicates point at their original; review tasks exist for non-approved
    by_id = {t.id: t for t in truths}
    for doc_id, (status, invoice_id) in statuses.items():
        loaded = db_session.get(Invoice, invoice_id)
        assert loaded is not None
        invoice = loaded
        if status is InvoiceStatus.DUPLICATE:
            original = by_id[doc_id].duplicate_of
            assert original is not None
            assert invoice.duplicate_of_id == statuses[original][1]
        if status is InvoiceStatus.AUTO_APPROVED:
            assert invoice.review_tasks == []
            assert invoice.gross_total is not None
            assert invoice.lines
            assert invoice.vat_breakdown
        else:
            assert invoice.review_tasks


def test_persisted_fields(db_session: Session, synthetic_dir: Path, tmp_path: Path) -> None:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    truth = next(t for t in load_ground_truth(synthetic_dir) if t.injected_error is None)
    invoice = add_invoice(db_session, deps.storage, synthetic_dir / truth.file)
    assert process_invoice(db_session, invoice.id, deps) is InvoiceStatus.AUTO_APPROVED
    db_session.expire_all()
    loaded = db_session.get(Invoice, invoice.id)
    assert loaded is not None
    invoice = loaded
    assert invoice.qr_payload == truth.qr_payload
    assert invoice.supplier is not None
    assert invoice.supplier.nif == truth.extraction.supplier.nif
    assert invoice.supplier.name == truth.extraction.supplier.name
    assert invoice.atcud == truth.extraction.atcud
    assert float(invoice.gross_total or 0) == truth.extraction.gross_total
    assert len(invoice.lines) == len(truth.extraction.lines)
    assert invoice.parser == "stub"
    assert invoice.text_boxes
    assert invoice.llm_provider == "fake"
    assert invoice.processing_ms is not None
    assert all(r.passed or r.severity == "info" for r in invoice.validation_results)


def test_reprocessing_is_idempotent(
    db_session: Session, synthetic_dir: Path, tmp_path: Path
) -> None:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    truth = next(t for t in load_ground_truth(synthetic_dir) if t.injected_error == "missing_qr")
    invoice = add_invoice(db_session, deps.storage, synthetic_dir / truth.file)
    assert process_invoice(db_session, invoice.id, deps) is InvoiceStatus.NEEDS_REVIEW
    # already decided: a second call is a no-op
    assert process_invoice(db_session, invoice.id, deps) is InvoiceStatus.NEEDS_REVIEW
    invoice.status = InvoiceStatus.PENDING
    db_session.flush()
    assert process_invoice(db_session, invoice.id, deps) is InvoiceStatus.NEEDS_REVIEW
    tasks = db_session.scalars(select(ReviewTask).where(ReviewTask.invoice_id == invoice.id)).all()
    assert len(tasks) == 1
    assert db_session.scalars(select(Supplier)).all()


class BrokenExtractor:
    name = "broken"

    def __init__(self, retryable: bool) -> None:
        self.retryable = retryable

    def extract(self, item: ExtractionInput) -> ExtractionResult:
        raise ExtractionError("boom", retryable=self.retryable)


def test_retryable_error_resets_to_pending(
    db_session: Session, synthetic_dir: Path, tmp_path: Path
) -> None:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    deps.extractor = BrokenExtractor(retryable=True)
    truth = load_ground_truth(synthetic_dir)[0]
    invoice = add_invoice(db_session, deps.storage, synthetic_dir / truth.file)
    with pytest.raises(RetryableProcessingError):
        process_invoice(db_session, invoice.id, deps)
    assert invoice.status is InvoiceStatus.PENDING
    assert invoice.error == "boom"


def test_non_retryable_extraction_error_goes_to_review(
    db_session: Session, synthetic_dir: Path, tmp_path: Path
) -> None:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    deps.extractor = BrokenExtractor(retryable=False)
    truth = next(t for t in load_ground_truth(synthetic_dir) if t.injected_error is None)
    invoice = add_invoice(db_session, deps.storage, synthetic_dir / truth.file)
    assert process_invoice(db_session, invoice.id, deps) is InvoiceStatus.NEEDS_REVIEW
    assert any(
        r.check_name == "extract.available" and not r.passed for r in invoice.validation_results
    )
    # header still filled from the QR code
    assert invoice.gross_total is not None


def test_unexpected_error_marks_failed(
    db_session: Session, synthetic_dir: Path, tmp_path: Path
) -> None:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    truth = load_ground_truth(synthetic_dir)[0]
    invoice = add_invoice(db_session, deps.storage, synthetic_dir / truth.file)
    (tmp_path / invoice.source_file).unlink()
    assert process_invoice(db_session, invoice.id, deps) is InvoiceStatus.FAILED
    assert invoice.error is not None
    assert "FileNotFoundError" in invoice.error


def test_reprocess_clears_stale_extraction(
    db_session: Session, synthetic_dir: Path, tmp_path: Path
) -> None:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    truth = next(t for t in load_ground_truth(synthetic_dir) if t.injected_error is None)
    invoice = add_invoice(db_session, deps.storage, synthetic_dir / truth.file)
    process_invoice(db_session, invoice.id, deps)
    assert invoice.extraction is not None
    invoice.status = InvoiceStatus.PENDING
    db_session.flush()
    deps.extractor = BrokenExtractor(retryable=False)
    assert process_invoice(db_session, invoice.id, deps) is InvoiceStatus.NEEDS_REVIEW
    assert invoice.extraction is None
    assert invoice.llm_provider is None
    assert invoice.lines == []
