"""Plain-dict representation of an invoice, shared by the JSON export and the webhook."""

from __future__ import annotations

from typing import Any

from db.models import Invoice


def _money(value: Any) -> str | None:
    return None if value is None else str(value)


def invoice_to_dict(invoice: Invoice) -> dict[str, Any]:
    supplier = invoice.supplier
    return {
        "id": invoice.id,
        "status": invoice.status.value,
        "supplier": {
            "nif": supplier.nif if supplier else None,
            "name": supplier.name if supplier else None,
            "address": supplier.address if supplier else None,
        },
        "buyer_nif": invoice.buyer_nif,
        "doc_type": invoice.doc_type,
        "doc_number": invoice.doc_number,
        "atcud": invoice.atcud,
        "issue_date": invoice.issue_date.isoformat() if invoice.issue_date else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "currency": invoice.currency,
        "net_total": _money(invoice.net_total),
        "tax_total": _money(invoice.tax_total),
        "gross_total": _money(invoice.gross_total),
        "vat_breakdown": [
            {
                "fiscal_region": v.fiscal_region,
                "rate_type": v.rate_type,
                "taxable_base": _money(v.taxable_base),
                "vat_amount": _money(v.vat_amount),
            }
            for v in invoice.vat_breakdown
        ],
        "lines": [
            {
                "position": ln.position,
                "description": ln.description,
                "quantity": _money(ln.quantity),
                "unit": ln.unit,
                "unit_price": _money(ln.unit_price),
                "discount": _money(ln.discount),
                "vat_rate": _money(ln.vat_rate),
                "line_total": _money(ln.line_total),
            }
            for ln in invoice.lines
        ],
        "corrections": invoice.corrections,
        "source_file": invoice.original_filename,
        "processed_at": invoice.processed_at.isoformat() if invoice.processed_at else None,
    }


CSV_HEADER = [
    "id", "status", "supplier_nif", "supplier_name", "buyer_nif", "doc_type", "doc_number",
    "atcud", "issue_date", "due_date", "currency", "net_total", "tax_total", "gross_total",
]  # fmt: skip
CSV_LINE_HEADER = [
    "line_position", "line_description", "line_quantity", "line_unit", "line_unit_price",
    "line_discount", "line_vat_rate", "line_total",
]  # fmt: skip


def invoice_csv_row(data: dict[str, Any]) -> list[Any]:
    return [
        data["id"], data["status"], data["supplier"]["nif"], data["supplier"]["name"],
        data["buyer_nif"], data["doc_type"], data["doc_number"], data["atcud"],
        data["issue_date"], data["due_date"], data["currency"], data["net_total"],
        data["tax_total"], data["gross_total"],
    ]  # fmt: skip
