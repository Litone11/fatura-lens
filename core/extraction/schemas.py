"""Schema of what the LLM extracts from an invoice.

It deliberately uses simple JSON types (strings, numbers, ISO dates as strings) so it
works with structured-output JSON schemas; conversion to ``Decimal``/``date`` happens in
:mod:`core.extraction.normalize`. The LLM extracts every field it can read, *including*
the ones the QR code also carries, so the two sources can be cross-validated.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExtractedParty(_Strict):
    name: str | None = Field(None, description="Legal or trade name as printed")
    nif: str | None = Field(
        None, description="Tax number (NIF/NIPC) exactly as printed, digits only, no country prefix"
    )
    address: str | None = Field(None, description="Full postal address as printed, one line")


class ExtractedLine(_Strict):
    description: str = Field(description="Item or service description")
    quantity: float | None = Field(None, description="Quantity")
    unit: str | None = Field(None, description="Unit of measure as printed (un, kg, h, L, …)")
    unit_price: float | None = Field(None, description="Unit price before VAT and discount")
    discount: float | None = Field(None, description="Discount AMOUNT for the line (not percent)")
    vat_rate: float | None = Field(None, description="VAT rate in percent, e.g. 23, 13, 6, 0")
    line_total: float | None = Field(None, description="Line total after discount and BEFORE VAT")


class ExtractedVatSummary(_Strict):
    vat_rate: float = Field(description="VAT rate in percent (0 for exempt)")
    taxable_base: float = Field(description="Taxable base (incidência) for this rate")
    vat_amount: float = Field(description="VAT amount for this rate")


class ExtractedInvoice(_Strict):
    supplier: ExtractedParty = Field(description="Issuer of the invoice")
    buyer: ExtractedParty = Field(description="Customer (adquirente)")
    doc_type: str | None = Field(
        None, description="Document type code: FT, FS, FR, NC or ND (fatura, simplificada, …)"
    )
    doc_number: str | None = Field(
        None, description="Document number exactly as printed, e.g. 'FT 2026A/123'"
    )
    atcud: str | None = Field(None, description="ATCUD code exactly as printed")
    issue_date: str | None = Field(None, description="Issue date, ISO format YYYY-MM-DD")
    due_date: str | None = Field(None, description="Due date, ISO format YYYY-MM-DD")
    payment_terms: str | None = Field(None, description="Payment terms as printed")
    currency: str | None = Field(None, description="ISO 4217 currency code, e.g. EUR")
    net_total: float | None = Field(None, description="Total before VAT")
    tax_total: float | None = Field(None, description="Total VAT (and other taxes)")
    gross_total: float | None = Field(None, description="Total to pay including VAT")
    vat_summary: list[ExtractedVatSummary] = Field(
        default_factory=list, description="VAT summary table: one row per rate"
    )
    lines: list[ExtractedLine] = Field(default_factory=list, description="Invoice line items")
