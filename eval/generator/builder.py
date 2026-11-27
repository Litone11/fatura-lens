"""Build synthetic invoices with coherent arithmetic, a valid fiscal QR code and optional
deliberately injected errors (used to measure false auto-approvals)."""

from __future__ import annotations

import random
import string
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from faker import Faker

from core.extraction.schemas import (
    ExtractedInvoice,
    ExtractedLine,
    ExtractedParty,
    ExtractedVatSummary,
)
from core.nif import CONSUMIDOR_FINAL, check_digit, generate_nif
from core.qr.builder import build_qr
from core.qr.schema import FiscalQR, FiscalRegion, VatBlock
from core.vat import VatTable
from eval.generator.catalog import CATEGORIES, PAYMENT_TERMS, Category, Item

CENT = Decimal("0.01")

ERROR_TYPES = (
    "invalid_issuer_nif",
    "future_date",
    "wrong_vat_rate",
    "printed_total_mismatch",
    "line_sum_mismatch",
    "qr_buyer_mismatch",
    "missing_qr",
    "duplicate",
)

_REGION_CITIES: dict[FiscalRegion, tuple[str, ...]] = {
    "PT": ("Lisboa", "Porto", "Braga", "Coimbra", "Faro", "Aveiro", "Setúbal", "Leiria", "Évora"),
    "PT-AC": ("Ponta Delgada", "Angra do Heroísmo", "Horta", "Ribeira Grande"),
    "PT-MA": ("Funchal", "Machico", "Câmara de Lobos", "Santa Cruz"),
}
_DOC_LABEL = {"FT": "Fatura", "FS": "Fatura Simplificada", "FR": "Fatura-Recibo"}


def money(value: Decimal | float) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Party:
    name: str
    nif: str
    address: str


@dataclass
class Line:
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    discount: Decimal
    vat_rate: Decimal
    line_total: Decimal


@dataclass
class VatRow:
    rate: Decimal
    base: Decimal
    vat: Decimal


@dataclass
class SupplierProfile:
    party: Party
    category: Category
    region: FiscalRegion
    series: str
    atcud_code: str
    certificate: str
    next_seq: int = 1


@dataclass
class SynthInvoice:
    supplier: Party
    buyer: Party
    doc_type: str
    doc_number: str
    atcud: str
    issue_date: date
    due_date: date | None
    payment_terms: str | None
    region: FiscalRegion
    lines: list[Line]
    vat_rows: list[VatRow]
    net_total: Decimal
    tax_total: Decimal
    gross_total: Decimal
    certificate: str
    hash4: str
    qr_payload: str | None = None
    currency: str = "EUR"
    notes: list[str] = field(default_factory=list)

    @property
    def doc_label(self) -> str:
        return _DOC_LABEL.get(self.doc_type, "Fatura")

    def extraction(self) -> ExtractedInvoice:
        """What a perfect extractor reads from the printed document."""
        buyer_is_consumer = self.buyer.nif == CONSUMIDOR_FINAL
        return ExtractedInvoice(
            supplier=ExtractedParty(
                name=self.supplier.name, nif=self.supplier.nif, address=self.supplier.address
            ),
            buyer=ExtractedParty(
                name=None if buyer_is_consumer else self.buyer.name,
                nif=self.buyer.nif,
                address=None if buyer_is_consumer else self.buyer.address,
            ),
            doc_type=self.doc_type,
            doc_number=self.doc_number,
            atcud=self.atcud,
            issue_date=self.issue_date.isoformat(),
            due_date=self.due_date.isoformat() if self.due_date else None,
            payment_terms=self.payment_terms,
            currency=self.currency,
            net_total=float(self.net_total),
            tax_total=float(self.tax_total),
            gross_total=float(self.gross_total),
            vat_summary=[
                ExtractedVatSummary(
                    vat_rate=float(r.rate), taxable_base=float(r.base), vat_amount=float(r.vat)
                )
                for r in self.vat_rows
            ],
            lines=[
                ExtractedLine(
                    description=ln.description,
                    quantity=float(ln.quantity),
                    unit=ln.unit,
                    unit_price=float(ln.unit_price),
                    discount=float(ln.discount) if ln.discount else None,
                    vat_rate=float(ln.vat_rate),
                    line_total=float(ln.line_total),
                )
                for ln in self.lines
            ],
        )


class InvoiceFactory:
    """Stateful generator: keeps a supplier pool (so suppliers repeat and build history)."""

    def __init__(
        self,
        vat_table: VatTable,
        rng: random.Random,
        *,
        n_suppliers: int = 40,
        start: date | None = None,
        end: date | None = None,
        today: date | None = None,
        region_weights: dict[FiscalRegion, float] | None = None,
    ) -> None:
        self.vat = vat_table
        self.rng = rng
        self.fake = Faker("pt_PT")
        self.fake.seed_instance(rng.randint(0, 2**31))
        self.today = today or date.today()
        self.end = end or self.today - timedelta(days=7)
        self.start = start or self.end - timedelta(days=540)
        weights = region_weights or {"PT": 0.8, "PT-AC": 0.1, "PT-MA": 0.1}
        self.suppliers = [self._supplier(weights) for _ in range(n_suppliers)]
        self.supplier_weights = [rng.paretovariate(1.2) for _ in self.suppliers]
        self.buyers = [self._company_party("PT") for _ in range(3)]

    # ------------------------------------------------------------------ parties

    def _address(self, region: FiscalRegion) -> str:
        city = self.rng.choice(_REGION_CITIES[region])
        return f"{self.fake.street_address()}, {self.fake.postcode()} {city}"

    def _company_party(self, region: FiscalRegion, suffix: str | None = None) -> Party:
        surname = self.fake.last_name()
        legal = self.rng.choice(["Lda", "Lda.", "S.A.", "Unipessoal Lda"])
        trade = suffix or self.rng.choice(["Comércio", "Serviços", "Indústria", "Consultores"])
        name = f"{surname} {trade}, {legal}"
        return Party(name=name, nif=generate_nif("5", self.rng), address=self._address(region))

    def _supplier(self, weights: dict[FiscalRegion, float]) -> SupplierProfile:
        region = self.rng.choices(list(weights), weights=list(weights.values()))[0]
        category = self.rng.choice(CATEGORIES)
        party = self._company_party(region, self.rng.choice(category.trade_suffixes))
        code = "".join(self.rng.choices(string.ascii_uppercase + string.digits, k=8))
        return SupplierProfile(
            party=party,
            category=category,
            region=region,
            series=f"{self.rng.choice('ABCDEFG')}{self.rng.randint(1, 9)}",
            atcud_code=code,
            certificate=str(self.rng.randint(1, 9999)),
            next_seq=self.rng.randint(1, 400),
        )

    # ------------------------------------------------------------------ invoices

    def _line(self, item: Item, region: FiscalRegion, on: date) -> Line:
        rng = self.rng
        if item.fractional and item.unit == "h":
            quantity = Decimal(rng.randint(1, 16)) / 2
        elif item.fractional:
            quantity = Decimal(str(round(rng.uniform(0.2, 45 if item.unit == "L" else 6), 3)))
        else:
            quantity = Decimal(
                rng.choices([1, 2, 3, 4, 5, 6, 10, 12], [40, 20, 10, 8, 6, 6, 5, 5])[0]
            )
        unit_price = money(rng.uniform(*item.price_range))
        gross = money(quantity * unit_price)
        discount = (
            money(gross * rng.choice([5, 10, 15]) / 100) if rng.random() < 0.15 else Decimal(0)
        )
        rate = Decimal(0) if item.rate == "exempt" else self.vat.rate(region, on, item.rate)
        return Line(
            item.description, quantity, item.unit, unit_price, discount, rate, gross - discount
        )

    @staticmethod
    def _vat_rows(lines: list[Line]) -> list[VatRow]:
        bases: dict[Decimal, Decimal] = defaultdict(Decimal)
        for ln in lines:
            bases[ln.vat_rate] += ln.line_total
        return [
            VatRow(rate=rate, base=money(base), vat=money(base * rate / 100))
            for rate, base in sorted(bases.items())
        ]

    def _qr(self, inv: SynthInvoice) -> FiscalQR:
        slots: dict[str, Decimal] = {}
        rates = self.vat.rates(inv.region, inv.issue_date).by_type()
        by_rate = {v: k for k, v in rates.items()}
        for row in inv.vat_rows:
            if row.rate == 0:
                slots["exempt_base"] = row.base
                continue
            # an unexpected rate (injected error) is declared in the normal-rate slot
            rate_type = by_rate.get(row.rate, "normal")
            slots[f"{rate_type}_base"] = slots.get(f"{rate_type}_base", Decimal(0)) + row.base
            slots[f"{rate_type}_vat"] = slots.get(f"{rate_type}_vat", Decimal(0)) + row.vat
        return FiscalQR(
            issuer_nif=inv.supplier.nif,
            buyer_nif=inv.buyer.nif,
            buyer_country="PT",
            doc_type=inv.doc_type,
            doc_status="N",
            doc_date=inv.issue_date,
            doc_id=inv.doc_number,
            atcud=inv.atcud,
            vat_blocks=(VatBlock(block="I", region=inv.region, **slots),),
            total_taxes=inv.tax_total,
            gross_total=inv.gross_total,
            hash4="".join(self.rng.choices(string.ascii_letters + string.digits, k=4)),
            certificate_number=inv.certificate,
        )

    def invoice(self, error: str | None = None) -> SynthInvoice:
        rng = self.rng
        profile = rng.choices(self.suppliers, weights=self.supplier_weights)[0]
        cat = profile.category
        doc_type = rng.choices(["FT", "FS", "FR"], [75, 15, 10])[0]
        if cat.name in ("restauracao", "combustivel") and rng.random() < 0.6:
            doc_type = "FS"
        consumer = doc_type == "FS" and rng.random() < 0.5
        buyer = (
            Party("Consumidor final", CONSUMIDOR_FINAL, "") if consumer else rng.choice(self.buyers)
        )

        span = (self.end - self.start).days
        issue = self.start + timedelta(days=rng.randint(0, span))
        if error == "future_date":
            # far enough ahead to still be "future" whenever the evaluation runs
            issue = self.today + timedelta(days=rng.randint(400, 900))
        terms = None if doc_type != "FT" else rng.choice(PAYMENT_TERMS)
        due = None
        if terms:
            days = next((int(t) for t in terms.split() if t.isdigit()), 0)
            due = issue + timedelta(days=days)

        n_lines = min(cat.max_lines, max(1, int(rng.expovariate(1 / 3)) + 1))
        lines = [self._line(rng.choice(cat.items), profile.region, issue) for _ in range(n_lines)]
        if error == "wrong_vat_rate":
            wrong = Decimal(23) if profile.region != "PT" else Decimal(22)
            victim = rng.randrange(len(lines))
            lines[victim] = replace(lines[victim], vat_rate=wrong)

        seq = profile.next_seq
        profile.next_seq += 1
        supplier = profile.party
        if error == "invalid_issuer_nif":
            body = supplier.nif[:8]
            bad = str((check_digit(body) + rng.randint(1, 9)) % 10)
            supplier = replace(supplier, nif=body + bad)

        vat_rows = self._vat_rows(lines)
        net = sum((ln.line_total for ln in lines), Decimal(0))
        tax = sum((r.vat for r in vat_rows), Decimal(0))
        inv = SynthInvoice(
            supplier=supplier,
            buyer=buyer,
            doc_type=doc_type,
            doc_number=f"{doc_type} {issue.year}{profile.series}/{seq}",
            atcud=f"{profile.atcud_code}-{seq}",
            issue_date=issue,
            due_date=due,
            payment_terms=terms,
            region=profile.region,
            lines=lines,
            vat_rows=vat_rows,
            net_total=net,
            tax_total=tax,
            gross_total=net + tax,
            certificate=profile.certificate,
            hash4="",
        )
        if any(r.rate == 0 for r in vat_rows):
            inv.notes.append("Isento ao abrigo do artigo 9.º do CIVA")

        qr = self._qr(inv)
        inv.hash4 = qr.hash4
        if error == "qr_buyer_mismatch":
            other = generate_nif("5", rng)
            qr = qr.model_copy(update={"buyer_nif": other})
        inv.qr_payload = None if error == "missing_qr" else build_qr(qr)

        # Errors that only affect what is printed (the QR keeps the original values)
        if error == "printed_total_mismatch":
            delta = money(rng.choice([-1, 1]) * rng.uniform(0.5, 25))
            inv.gross_total = max(inv.gross_total + delta, CENT)
        elif error == "line_sum_mismatch":
            victim = rng.randrange(len(inv.lines))
            delta = money(rng.uniform(1, 20))
            inv.lines[victim] = replace(
                inv.lines[victim], line_total=inv.lines[victim].line_total + delta
            )
        return inv
