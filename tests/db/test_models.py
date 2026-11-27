from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.models import (
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    ReviewTask,
    Severity,
    Supplier,
    ValidationResult,
    VatBreakdown,
)

pytestmark = pytest.mark.db


def make_invoice(**overrides: object) -> Invoice:
    values: dict[str, object] = {
        "source_file": "storage/abc.pdf",
        "file_sha256": "a" * 64,
        "gross_total": Decimal("12.30"),
    }
    values.update(overrides)
    return Invoice(**values)


def test_invoice_defaults_and_relationships(db_session: Session) -> None:
    supplier = Supplier(nif="500000000", name="Exemplo, Lda")
    invoice = make_invoice(supplier=supplier, atcud="JFJ4RFQ3-42")
    invoice.lines.append(
        InvoiceLine(
            position=1, description="Café", quantity=Decimal("2"), line_total=Decimal("1.40")
        )
    )
    invoice.vat_breakdown.append(
        VatBreakdown(
            fiscal_region="PT",
            rate_type="normal",
            taxable_base=Decimal("10.00"),
            vat_amount=Decimal("2.30"),
        )
    )
    invoice.validation_results.append(
        ValidationResult(check_name="qr.present", passed=True, severity=Severity.ERROR)
    )
    invoice.review_tasks.append(ReviewTask(reason="manual check"))
    db_session.add(invoice)
    db_session.flush()
    db_session.expire_all()

    loaded = db_session.scalars(select(Invoice)).one()
    assert loaded.status is InvoiceStatus.PENDING
    assert loaded.currency == "EUR"
    assert loaded.created_at is not None
    assert loaded.supplier is not None
    assert loaded.supplier.nif == "500000000"
    assert loaded.lines[0].quantity == Decimal("2.0000")
    assert loaded.vat_breakdown[0].vat_amount == Decimal("2.30")
    assert loaded.validation_results[0].severity is Severity.ERROR


def test_extraction_json_round_trip(db_session: Session) -> None:
    db_session.add(make_invoice(extraction={"supplier": {"name": "X"}, "lines": []}))
    db_session.flush()
    db_session.expire_all()
    assert db_session.scalars(select(Invoice)).one().extraction == {
        "supplier": {"name": "X"},
        "lines": [],
    }


def test_supplier_nif_is_unique(db_session: Session) -> None:
    db_session.add_all([Supplier(nif="500000000"), Supplier(nif="500000000")])
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_cascade_delete(db_session: Session) -> None:
    invoice = make_invoice()
    invoice.lines.append(InvoiceLine(position=1, description="x"))
    db_session.add(invoice)
    db_session.flush()
    db_session.delete(invoice)
    db_session.flush()
    assert db_session.scalars(select(InvoiceLine)).all() == []
