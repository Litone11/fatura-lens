"""Randomised layouts for training data diversity.

``styled`` assembles the usual invoice blocks with a randomly drawn :class:`Style`
(labels, fonts, number/date formats, block positions, table look, distracting text) so a
fine-tuned model learns to *read* invoices instead of memorising four templates.
``boxed`` is a structurally different layout kept out of training to measure how well
a model generalises to an unseen layout.
"""

from __future__ import annotations

import io
import random
import string
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Table, TableStyle

from eval.generator.builder import SynthInvoice
from eval.generator.render import fmt_qty, qr_reader

FONTS = {
    "Helvetica": ("Helvetica", "Helvetica-Bold"),
    "Times": ("Times-Roman", "Times-Bold"),
    "Courier": ("Courier", "Courier-Bold"),
}
LABELS: dict[str, tuple[str, ...]] = {
    "desc": ("Descrição", "Designação", "Artigo", "Produto/Serviço", "Descritivo"),
    "qty": ("Qtd.", "Quant.", "Qt", "Quantidade"),
    "unit": ("Un.", "Unid.", "UN"),
    "price": ("Preço Unit.", "P. Unit.", "Preço", "Valor Unit."),
    "disc": ("Desc.", "Desconto", "Desc. €"),
    "vat": ("IVA", "Taxa", "% IVA", "IVA %"),
    "total": ("Total", "Valor", "Total Líq.", "Montante", "Líquido"),
    "net": ("Total Ilíquido", "Subtotal", "Base Tributável", "Total s/ IVA", "Valor Líquido"),
    "tax": ("Total IVA", "IVA", "Imposto", "Valor IVA"),
    "gross": ("Total a Pagar", "Total", "Total Documento", "A Pagar", "Total c/ IVA"),
    "date": ("Data", "Data de emissão", "Data Doc.", "Emitida em"),
    "due": ("Vencimento", "Data de vencimento", "Data limite", "Pagar até"),
    "client": ("Cliente", "Exmo.(s) Sr.(s)", "Adquirente", "Faturar a"),
    "nif": ("NIF", "Contribuinte", "N.º Contribuinte", "NIPC"),
    "terms": ("Condições", "Condições de pagamento", "Pagamento"),
    "vat_title": ("Resumo de IVA", "Quadro de IVA", "Impostos", "Taxas de IVA"),
    "base": ("Incidência", "Base", "Base Trib."),
}
DOC_TITLES = {
    "FT": ("FATURA", "Fatura", "Fatura n.º"),
    "FS": ("FATURA SIMPLIFICADA", "Fatura Simplificada"),
    "FR": ("FATURA-RECIBO", "Fatura-Recibo", "Fatura / Recibo"),
}


@dataclass
class Style:
    regular: str
    bold: str
    size: float
    labels: dict[str, str]
    thousands: str
    currency: str  # "€", " EUR" or ""
    date_fmt: str
    rate_fmt: str  # "23%", "23,00%" or "23"
    supplier_right: bool
    qr_corner: str  # "bottom-left", "bottom-right", "top-right"
    table_look: str  # "grid", "lines", "zebra", "plain"
    unit_in_qty: bool
    ref_column: bool
    vat_inline: bool
    accent: colors.Color
    distractors: list[str]
    jitter: tuple[float, float]

    @classmethod
    def draw(cls, rng: random.Random) -> Style:
        regular, bold = FONTS[rng.choice(list(FONTS))]
        letters = string.digits
        iban = (
            "PT50 "
            + " ".join("".join(rng.choices(letters, k=4)) for _ in range(5))
            + " "
            + rng.choice(letters)
        )
        distractors = rng.sample(
            [
                f"IBAN: {iban}",
                f"Tel.: 2{rng.randint(10000000, 99999999)}",
                f"Email: geral@{rng.choice(['empresa', 'loja'])}{rng.randint(1, 99)}.pt",
                f"Capital social: {rng.choice([5000, 25000, 50000, 100000])} €",
                f"Conservatória do Registo Comercial — matrícula n.º {rng.randint(1000, 99999)}",
                "Original",
                "Pág. 1/1",
                "Obrigado pela preferência!",
                f"Encomenda n.º {rng.randint(1000, 99999)}",
            ],
            k=rng.randint(0, 4),
        )
        return cls(
            regular=regular,
            bold=bold,
            size=rng.choice([8, 8.5, 9, 9.5, 10]),
            labels={k: rng.choice(v) for k, v in LABELS.items()},
            thousands=rng.choice([".", ".", " ", ""]),
            currency=rng.choice(["€", "€", " EUR", ""]),
            date_fmt=rng.choice(["%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y"]),
            rate_fmt=rng.choice(["{}%", "{},00%", "{}"]),
            supplier_right=rng.random() < 0.3,
            qr_corner=rng.choice(["bottom-left", "bottom-right", "top-right"]),
            table_look=rng.choice(["grid", "lines", "zebra", "plain"]),
            unit_in_qty=rng.random() < 0.3,
            ref_column=rng.random() < 0.3,
            vat_inline=rng.random() < 0.4,
            accent=colors.HexColor(
                rng.choice(["#1f3a5f", "#6b2737", "#2e5e4e", "#444444", "#7a4f01"])
            ),
            distractors=distractors,
            jitter=(rng.uniform(-6, 6) * mm, rng.uniform(-8, 4) * mm),
        )

    def money(self, value: Decimal, *, symbol: bool = False) -> str:
        integer, _, cents = f"{abs(value):.2f}".partition(".")
        groups: list[str] = []
        while integer:
            groups.insert(0, integer[-3:])
            integer = integer[:-3]
        text = f"{'-' if value < 0 else ''}{self.thousands.join(groups)},{cents}"
        if symbol and self.currency:
            text += self.currency if self.currency.startswith(" ") else f" {self.currency}"
        return text

    def rate(self, value: Decimal) -> str:
        whole = f"{value.normalize():f}".replace(".", ",")
        return self.rate_fmt.format(whole)

    def date(self, value: date) -> str:
        return value.strftime(self.date_fmt)


def _doc_title(inv: SynthInvoice, rng: random.Random) -> str:
    return rng.choice(DOC_TITLES.get(inv.doc_type, ("Fatura",)))


def _table(inv: SynthInvoice, st: Style, rng: random.Random, width: float) -> Table:
    lb = st.labels
    has_discount = any(ln.discount for ln in inv.lines)
    header = ([("Ref.")] if st.ref_column else []) + [lb["desc"], lb["qty"]]
    if not st.unit_in_qty:
        header.append(lb["unit"])
    header.append(lb["price"])
    if has_discount:
        header.append(lb["disc"])
    header += [lb["vat"], lb["total"]]
    rows = [header]
    for ln in inv.lines:
        qty = fmt_qty(ln.quantity) + (f" {ln.unit}" if st.unit_in_qty else "")
        row = (
            [f"{rng.choice(string.ascii_uppercase)}{rng.randint(100, 9999)}"]
            if st.ref_column
            else []
        )
        row += [ln.description, qty]
        if not st.unit_in_qty:
            row.append(ln.unit)
        row.append(st.money(ln.unit_price))
        if has_discount:
            row.append(st.money(ln.discount) if ln.discount else "")
        row += [st.rate(ln.vat_rate), st.money(ln.line_total)]
        rows.append(row)
    desc_w = 62 * mm if not st.ref_column else 50 * mm
    other = (width - desc_w - (14 * mm if st.ref_column else 0)) / (
        len(header) - 1 - (1 if st.ref_column else 0)
    )
    widths = (
        ([14 * mm] if st.ref_column else [])
        + [desc_w]
        + [other] * (len(header) - 1 - (1 if st.ref_column else 0))
    )
    table = Table(rows, colWidths=widths)
    style = [
        ("FONT", (0, 0), (-1, 0), st.bold, st.size - 0.5),
        ("FONT", (0, 1), (-1, -1), st.regular, st.size - 0.5),
        ("ALIGN", (2 if st.ref_column else 1, 0), (-1, -1), "RIGHT"),
    ]
    if st.table_look == "grid":
        style += [
            ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
            ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
        ]
    elif st.table_look == "lines":
        style += [
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, st.accent),
            ("LINEBELOW", (0, -1), (-1, -1), 0.5, colors.grey),
        ]
    elif st.table_look == "zebra":
        style += [
            ("BACKGROUND", (0, 0), (-1, 0), st.accent),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ]
        style += [
            ("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f1f1f1"))
            for i in range(2, len(rows), 2)
        ]
    table.setStyle(TableStyle(style))
    return table


def styled(inv: SynthInvoice, rng: random.Random | None = None) -> bytes:
    rng = rng or random.Random(inv.atcud)
    st = Style.draw(rng)
    lb = st.labels
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4)
    width, height = A4
    jx, jy = st.jitter
    left, right = 18 * mm + jx, width - 18 * mm + jx
    top = height - 20 * mm + jy

    # supplier block
    sx, align = (right, "right") if st.supplier_right else (left, "left")
    draw = c.drawRightString if align == "right" else c.drawString
    c.setFillColor(st.accent)
    c.setFont(st.bold, st.size + 4)
    draw(sx, top, inv.supplier.name)
    c.setFillColor(colors.black)
    c.setFont(st.regular, st.size)
    draw(sx, top - 6 * mm, inv.supplier.address)
    draw(sx, top - 11 * mm, f"{lb['nif']}: {inv.supplier.nif}")
    for i, extra in enumerate(st.distractors[:2]):
        draw(sx, top - (16 + 5 * i) * mm, extra)

    # document block (opposite side)
    dx = left if st.supplier_right else right
    ddraw = c.drawString if st.supplier_right else c.drawRightString
    y = top - 32 * mm
    c.setFont(st.bold, st.size + 5)
    ddraw(dx, y, _doc_title(inv, rng))
    c.setFont(st.regular, st.size)
    info = [f"N.º {inv.doc_number}", f"{lb['date']}: {st.date(inv.issue_date)}"]
    if inv.due_date:
        info.append(f"{lb['due']}: {st.date(inv.due_date)}")
    for i, text in enumerate(info):
        ddraw(dx, y - (6 + 5 * i) * mm, text)

    # client block: under the supplier when it is on the left, else on the right side
    cx = left if not st.supplier_right else left + 95 * mm
    cy = y - 2 * mm
    c.setFont(st.bold, st.size)
    c.drawString(cx, cy, lb["client"])
    c.setFont(st.regular, st.size)
    client = (
        [inv.buyer.name, inv.buyer.address, f"{lb['nif']}: {inv.buyer.nif}"]
        if inv.buyer.address
        else ["Consumidor final", f"{lb['nif']}: {inv.buyer.nif}"]
    )
    for i, text in enumerate(client):
        c.drawString(cx, cy - (5 + 5 * i) * mm, text[:60])

    # lines
    table = _table(inv, st, rng, right - left)
    _, th = table.wrapOn(c, width, height)
    table_top = cy - 30 * mm
    table.drawOn(c, left, table_top - th)
    y = table_top - th - 8 * mm

    # VAT summary + totals
    c.setFont(st.regular, st.size)
    if st.vat_inline:
        for row in inv.vat_rows:
            c.drawString(
                left,
                y,
                f"{lb['vat']} {st.rate(row.rate)} — {lb['base']}: {st.money(row.base)}  "
                f"{lb['vat']}: {st.money(row.vat)}",
            )
            y -= 5 * mm
    else:
        c.setFont(st.bold, st.size)
        c.drawString(left, y, lb["vat_title"])
        c.setFont(st.regular, st.size)
        for i, row in enumerate(inv.vat_rows):
            yy = y - (5 + 4.5 * i) * mm
            c.drawString(left, yy, st.rate(row.rate))
            c.drawRightString(left + 45 * mm, yy, st.money(row.base))
            c.drawRightString(left + 70 * mm, yy, st.money(row.vat))
    ty = table_top - th - 8 * mm
    for i, (label, value) in enumerate(
        ((lb["net"], inv.net_total), (lb["tax"], inv.tax_total), (lb["gross"], inv.gross_total))
    ):
        c.setFont(st.bold if i == 2 else st.regular, st.size + (1.5 if i == 2 else 0))
        c.drawString(right - 75 * mm, ty - 6 * i * mm, label)
        c.drawRightString(right, ty - 6 * i * mm, st.money(value, symbol=True))
    if inv.payment_terms:
        c.setFont(st.regular, st.size - 0.5)
        c.drawString(right - 75 * mm, ty - 22 * mm, f"{lb['terms']}: {inv.payment_terms}")

    # QR + legal footer
    qr_x, qr_y = {
        "bottom-left": (left, 24 * mm),
        "bottom-right": (right - 30 * mm, 24 * mm),
        "top-right": (right - 30 * mm, top - 60 * mm),
    }[st.qr_corner]
    if st.qr_corner == "top-right" and not st.supplier_right:
        qr_x, qr_y = (right - 30 * mm, 24 * mm)
    if inv.qr_payload:
        c.drawImage(qr_reader(inv.qr_payload), qr_x, qr_y, 30 * mm, 30 * mm)
    c.setFont(st.regular, 7)
    c.drawString(qr_x, qr_y - 9, f"ATCUD: {inv.atcud}")
    for i, note in enumerate([*inv.notes, *st.distractors[2:]]):
        c.drawString(
            left + (40 * mm if st.qr_corner == "bottom-left" else 0), 40 * mm - i * 4 * mm, note
        )
    c.drawString(
        left, 12 * mm, f"{inv.hash4}-Processado por programa certificado n.º {inv.certificate}/AT"
    )
    c.showPage()
    c.save()
    return buf.getvalue()


def boxed(inv: SynthInvoice, rng: random.Random | None = None) -> bytes:
    """Held-out layout: key-value grid header, boxed sections, per-rate totals grid."""
    rng = rng or random.Random(inv.atcud)
    st = Style.draw(rng)
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4)
    width, height = A4
    left, right = 15 * mm, width - 15 * mm
    top = height - 15 * mm

    c.setStrokeColor(colors.grey)
    c.roundRect(left, top - 30 * mm, 90 * mm, 30 * mm, 3 * mm)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(left + 4 * mm, top - 8 * mm, inv.supplier.name)
    c.setFont("Helvetica", 8)
    c.drawString(left + 4 * mm, top - 14 * mm, inv.supplier.address[:70])
    c.drawString(left + 4 * mm, top - 19 * mm, f"Contribuinte: {inv.supplier.nif}")
    if inv.qr_payload:
        c.drawImage(qr_reader(inv.qr_payload), right - 28 * mm, top - 28 * mm, 28 * mm, 28 * mm)
    c.setFont("Helvetica", 6.5)
    c.drawRightString(right, top - 31 * mm, f"ATCUD:{inv.atcud}")

    header = [
        ["Documento", "Número", "Data", "Vencimento", "Moeda"],
        [
            _doc_title(inv, rng),
            inv.doc_number,
            inv.issue_date.strftime("%d/%m/%Y"),
            inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "-",
            "EUR",
        ],
    ]
    grid = Table(header, colWidths=[38 * mm, 42 * mm, 28 * mm, 28 * mm, 18 * mm])
    grid.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, 0), "Helvetica", 6.5),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.grey),
                ("FONT", (0, 1), (-1, 1), "Helvetica-Bold", 8.5),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
            ]
        )
    )
    _, gh = grid.wrapOn(c, width, height)
    grid.drawOn(c, left, top - 40 * mm - gh)

    by = top - 48 * mm - gh
    c.roundRect(left, by - 22 * mm, right - left, 22 * mm, 2 * mm)
    c.setFont("Helvetica", 6.5)
    c.setFillColor(colors.grey)
    c.drawString(left + 4 * mm, by - 5 * mm, "DADOS DO CLIENTE")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 8.5)
    if inv.buyer.address:
        c.drawString(left + 4 * mm, by - 10 * mm, inv.buyer.name)
        c.drawString(left + 4 * mm, by - 15 * mm, inv.buyer.address[:90])
    else:
        c.drawString(left + 4 * mm, by - 10 * mm, "Consumidor final")
    c.drawString(left + 4 * mm, by - 20 * mm, f"NIF {inv.buyer.nif}")

    rows = [["Cód.", "Descrição do artigo", "Qtd", "Preço s/ IVA", "Desc.", "Taxa", "Total s/ IVA"]]
    for i, ln in enumerate(inv.lines, 1):
        rows.append(
            [
                f"{i:03d}",
                ln.description,
                f"{fmt_qty(ln.quantity)} {ln.unit}",
                st.money(ln.unit_price),
                st.money(ln.discount) if ln.discount else "",
                f"{ln.vat_rate.normalize():f}%",
                st.money(ln.line_total),
            ]
        )
    table = Table(rows, colWidths=[12 * mm, 64 * mm, 20 * mm, 24 * mm, 16 * mm, 14 * mm, 30 * mm])
    table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.5),
                ("FONT", (0, 1), (-1, -1), "Helvetica", 7.5),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.grey),
                ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
            ]
        )
    )
    _, th = table.wrapOn(c, width, height)
    ttop = by - 28 * mm
    table.drawOn(c, left, ttop - th)

    totals = [["Taxa", "Incidência", "IVA", "Total"]]
    for r in inv.vat_rows:
        totals.append(
            [
                f"{r.rate.normalize():f}%",
                st.money(r.base),
                st.money(r.vat),
                st.money(r.base + r.vat),
            ]
        )
    totals.append(
        ["Totais", st.money(inv.net_total), st.money(inv.tax_total), st.money(inv.gross_total)]
    )
    grid2 = Table(totals, colWidths=[18 * mm, 30 * mm, 26 * mm, 30 * mm])
    grid2.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), "Helvetica", 7.5),
                ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 8),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ]
        )
    )
    _, gh2 = grid2.wrapOn(c, width, height)
    grid2.drawOn(c, right - 104 * mm, ttop - th - 8 * mm - gh2)
    c.setFont("Helvetica-Bold", 12)
    c.drawRightString(
        right, ttop - th - 16 * mm - gh2, f"TOTAL A PAGAR  {st.money(inv.gross_total)} EUR"
    )
    if inv.payment_terms:
        c.setFont("Helvetica", 8)
        c.drawString(left, ttop - th - 16 * mm, f"Condições: {inv.payment_terms}")
    c.setFont("Helvetica", 6.5)
    for i, note in enumerate(inv.notes):
        c.drawString(left, 22 * mm - i * 4 * mm, note)
    c.drawString(
        left, 10 * mm, f"{inv.hash4}-Processado por programa certificado n.º {inv.certificate}/AT"
    )
    c.showPage()
    c.save()
    return buf.getvalue()
