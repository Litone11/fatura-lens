"""Invoice processing pipeline.

decode QR (deterministic) → parse document (Docling) → LLM extraction → validation
(+ duplicates and anomalies) → persist → status (auto-approved / review / duplicate).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import delete
from sqlalchemy.orm import Session

from core.duplicates import DocumentKey, DuplicateMatch, find_duplicates
from core.extraction.llm import (
    ExtractionError,
    ExtractionInput,
    ExtractionResult,
    Extractor,
    get_extractor,
)
from core.extraction.normalize import NormalizedInvoice
from core.extraction.parsing import DocumentParser, ParsedDocument, ParsingError, get_parser
from core.qr.decoder import find_fiscal_qr
from core.qr.schema import FiscalQR
from core.storage import Storage
from core.validation.engine import (
    ValidationPolicy,
    ValidationReport,
    decide,
    get_policy,
    make_context,
    run_validation,
)
from db import repository
from db.models import (
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    ReviewTask,
    ValidationResult,
    VatBreakdown,
)
from worker.events import on_invoice_approved

log = logging.getLogger(__name__)

PROCESSABLE = (InvoiceStatus.PENDING, InvoiceStatus.PROCESSING, InvoiceStatus.FAILED)


class RetryableProcessingError(RuntimeError):
    """Transient failure (e.g. LLM rate limit): the job should be retried."""


@dataclass
class PipelineDeps:
    parser: DocumentParser | None = None
    extractor: Extractor | None = None
    storage: Storage = field(default_factory=Storage)
    policy: ValidationPolicy | None = None
    today: date | None = None

    def get_parser(self) -> DocumentParser:
        if self.parser is None:
            self.parser = get_parser()
        return self.parser

    def get_extractor(self) -> Extractor:
        if self.extractor is None:
            self.extractor = get_extractor()
        return self.extractor


def process_invoice(
    session: Session, invoice_id: int, deps: PipelineDeps | None = None
) -> InvoiceStatus:
    deps = deps or PipelineDeps()
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise LookupError(f"invoice {invoice_id} not found")
    if invoice.status not in PROCESSABLE:
        log.info("invoice %s already processed (%s)", invoice_id, invoice.status)
        return invoice.status
    invoice.status = InvoiceStatus.PROCESSING
    invoice.error = None
    session.commit()

    started = time.perf_counter()
    try:
        status = _run(session, invoice, deps)
    except RetryableProcessingError as exc:
        session.rollback()
        invoice.status = InvoiceStatus.PENDING
        invoice.error = str(exc)
        session.commit()
        raise
    except Exception as exc:
        log.exception("processing invoice %s failed", invoice_id)
        session.rollback()
        invoice.status = InvoiceStatus.FAILED
        invoice.error = f"{type(exc).__name__}: {exc}"
        invoice.processing_ms = int((time.perf_counter() - started) * 1000)
        session.commit()
        return InvoiceStatus.FAILED
    invoice.processing_ms = int((time.perf_counter() - started) * 1000)
    invoice.processed_at = datetime.now(UTC)
    session.commit()
    if status in (InvoiceStatus.AUTO_APPROVED, InvoiceStatus.APPROVED):
        on_invoice_approved(invoice.id)
    return status


def _run(session: Session, invoice: Invoice, deps: PipelineDeps) -> InvoiceStatus:
    data = deps.storage.read(invoice.source_file)
    filename = invoice.original_filename or invoice.source_file

    qr_payload = find_fiscal_qr(data)
    parsed: ParsedDocument | None = None
    try:
        parsed = deps.get_parser().parse(data, filename)
    except ParsingError as exc:
        log.warning("parsing failed for invoice %s: %s", invoice.id, exc)

    extraction: ExtractionResult | None = None
    try:
        extraction = deps.get_extractor().extract(
            ExtractionInput(data, invoice.file_sha256, filename, parsed)
        )
    except ExtractionError as exc:
        if exc.retryable:
            raise RetryableProcessingError(str(exc)) from exc
        log.warning("extraction failed for invoice %s: %s", invoice.id, exc)
        invoice.error = str(exc)

    _clear_previous_results(session, invoice)
    invoice.qr_payload = qr_payload
    if parsed is not None:
        invoice.parser = parsed.parser
        invoice.parsed_text = parsed.markdown
        invoice.text_boxes = parsed.boxes_json()
    if extraction is not None:
        _store_extraction(invoice, extraction)

    ctx = make_context(
        qr_payload,
        extraction.normalized if extraction else None,
        today=deps.today or date.today(),
        policy=deps.policy or get_policy(),
        document_text=parsed.markdown if parsed is not None else None,
    )
    _apply_header(session, invoice, ctx.qr, extraction.normalized if extraction else None)
    session.flush()

    policy = ctx.policy
    supplier_nif = invoice.supplier.nif if invoice.supplier else None
    if supplier_nif:
        ctx.supplier_history = repository.supplier_history(session, supplier_nif, invoice.id)
    key = DocumentKey(
        invoice_id=invoice.id,
        file_sha256=invoice.file_sha256,
        supplier_nif=supplier_nif,
        supplier_name=invoice.supplier.name if invoice.supplier else None,
        atcud=invoice.atcud,
        doc_number=invoice.doc_number,
        gross_total=invoice.gross_total,
        issue_date=invoice.issue_date,
    )
    ctx.duplicates = find_duplicates(
        key,
        repository.duplicate_candidates(session, key, policy.duplicates.window_days),
        window_days=policy.duplicates.window_days,
        name_threshold=policy.duplicates.name_threshold,
    )

    report = run_validation(ctx)
    _store_validation(invoice, report)
    return _decide(invoice, report, ctx.duplicates)


def _clear_previous_results(session: Session, invoice: Invoice) -> None:
    for model in (InvoiceLine, VatBreakdown, ValidationResult):
        session.execute(delete(model).where(model.invoice_id == invoice.id))
    session.execute(
        delete(ReviewTask).where(
            ReviewTask.invoice_id == invoice.id, ReviewTask.resolved_at.is_(None)
        )
    )
    session.expire(invoice, ["lines", "vat_breakdown", "validation_results", "review_tasks"])
    # artefacts of a previous run must not survive a reprocess that fails to produce them
    for attr in (
        "qr_payload", "parser", "parsed_text", "text_boxes", "extraction", "llm_provider",
        "llm_model", "llm_input_tokens", "llm_output_tokens", "llm_cost", "llm_attempts",
        "duplicate_of_id",
    ):  # fmt: skip
        setattr(invoice, attr, None)


def _store_extraction(invoice: Invoice, extraction: ExtractionResult) -> None:
    invoice.extraction = extraction.invoice.model_dump(mode="json")
    invoice.llm_provider = extraction.provider
    invoice.llm_model = extraction.model
    invoice.llm_input_tokens = extraction.input_tokens + extraction.cache_read_tokens
    invoice.llm_output_tokens = extraction.output_tokens
    invoice.llm_cost = extraction.cost_usd
    invoice.llm_attempts = extraction.attempts
    for position, line in enumerate(extraction.normalized.lines, start=1):
        invoice.lines.append(
            InvoiceLine(
                position=position,
                description=line.description,
                quantity=line.quantity,
                unit=(line.unit or "")[:20] or None,
                unit_price=line.unit_price,
                discount=line.discount,
                vat_rate=line.vat_rate,
                line_total=line.line_total,
            )
        )


def _apply_header(
    session: Session, invoice: Invoice, qr: FiscalQR | None, ex: NormalizedInvoice | None
) -> None:
    """Canonical header values: the QR code when available (deterministic), else the LLM."""
    supplier_nif = qr.issuer_nif if qr else (ex.supplier_nif if ex else None)
    if supplier_nif:
        invoice.supplier = repository.upsert_supplier(
            session,
            supplier_nif,
            ex.supplier_name if ex else None,
            ex.supplier_address if ex else None,
        )
    if qr is not None:
        invoice.buyer_nif = qr.buyer_nif
        invoice.atcud = qr.atcud
        invoice.doc_type = qr.doc_type
        invoice.doc_number = qr.doc_id
        invoice.issue_date = qr.doc_date
        invoice.gross_total = qr.gross_total
        invoice.tax_total = qr.total_taxes
        invoice.net_total = qr.net_total
        for block in qr.vat_blocks:
            if block.region == "0":
                continue
            if block.exempt_base is not None:
                invoice.vat_breakdown.append(
                    VatBreakdown(
                        fiscal_region=block.region,
                        rate_type="exempt",
                        taxable_base=block.exempt_base,
                        vat_amount=Decimal(0),
                        source="qr",
                    )
                )
            for rate_type, base, vat in block.rate_pairs():
                invoice.vat_breakdown.append(
                    VatBreakdown(
                        fiscal_region=block.region,
                        rate_type=rate_type,
                        taxable_base=base,
                        vat_amount=vat,
                        source="qr",
                    )
                )
    elif ex is not None:
        invoice.buyer_nif = ex.buyer_nif
        invoice.atcud = ex.atcud
        invoice.doc_type = (ex.doc_type or "")[:2] or None
        invoice.doc_number = ex.doc_number
        invoice.issue_date = ex.issue_date
        invoice.gross_total = ex.gross_total
        invoice.tax_total = ex.tax_total
        invoice.net_total = ex.net_total
    if ex is not None:
        invoice.due_date = ex.due_date
        invoice.currency = ex.currency[:3] or "EUR"


def _store_validation(invoice: Invoice, report: ValidationReport) -> None:
    for r in report.results:
        invoice.validation_results.append(
            ValidationResult(
                check_name=r.check_name,
                passed=r.passed,
                expected=r.expected,
                actual=r.actual,
                severity=r.severity,
                field=r.field,
                message=r.message,
            )
        )


def _decide(
    invoice: Invoice, report: ValidationReport, duplicates: list[DuplicateMatch]
) -> InvoiceStatus:
    decision = decide(report, duplicates)
    invoice.status = InvoiceStatus(decision)
    if decision == "duplicate":
        original = next(d for d in duplicates if d.exact)
        invoice.duplicate_of_id = original.invoice_id
        invoice.review_tasks.append(ReviewTask(reason=f"Duplicate: {original.reason}"))
    elif decision == "needs_review":
        invoice.review_tasks.append(ReviewTask(reason=report.summary()))
    return invoice.status
