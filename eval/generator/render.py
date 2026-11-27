"""Render synthetic invoices to PDF with several visual layouts (reportlab)."""

from __future__ import annotations

import io
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import segno
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Table, TableStyle

from eval.generator.builder import SynthInvoice

Layout = Callable[[SynthInvoice], bytes]


# --------------------------------------------------------------------------- formatting


def fmt_money(value: Decimal, *, thousands: str = ".", symbol: bool = True) -> str:
    sign = "-" if value < 0 else ""
    integer, _, cents = f"{abs(value):.2f}".partition(".")
    groups: list[str] = []
    while integer:
        groups.insert(0, integer[-3:])
        integer = integer[:-3]
    text = f"{sign}{thousands.join(groups)},{cents}"
    return f"{text} €" if symbol else text


def fmt_qty(value: Decimal) -> str:
    text = f"{value.normalize():f}"
    return text.replace(".", ",")


def fmt_rate(value: Decimal) -> str:
    return f"{value.normalize():f}%".replace(".", ",")


def fmt_date(value: date, style: str) -> str:
    return {
        "dmy-": value.strftime("%d-%m-%Y"),
        "dmy/": value.strftime("%d/%m/%Y"),
        "iso": value.isoformat(),
    }[style]


def qr_reader(payload: str) -> ImageReader:
    buf = io.BytesIO()
    segno.make(payload, error="m", micro=False).save(buf, kind="png", scale=8, border=2)
    buf.seek(0)
    return ImageReader(buf)


def _draw_qr(c: Canvas, inv: SynthInvoice, x: float, y: float, size: float = 30 * mm) -> None:
    """Draw the QR (if any) with the ATCUD printed below it, as required by law."""
    if inv.qr_payload:
        c.drawImage(qr_reader(inv.qr_payload), x, y, size, size)
    c.setFont("Helvetica", 7)
    c.drawString(x, y - 9, f"ATCUD: {inv.atcud}")


def _footer(inv: SynthInvoice) -> str:
    return f"{inv.hash4}-Processado por programa certificado n.º {inv.certificate}/AT"


def _line_rows(inv: SynthInvoice, thousands: str) -> list[list[str]]:
    rows = []
    for ln in inv.lines:
        rows.append(
            [
                ln.description,
                fmt_qty(ln.quantity),
                ln.unit,
                fmt_money(ln.unit_price, thousands=thousands, symbol=False),
                fmt_money(ln.discount, thousands=thousands, symbol=False) if ln.discount else "",
                fmt_rate(ln.vat_rate),
                fmt_money(ln.line_total, thousands=thousands, symbol=False),
            ]
        )
    return rows


def _vat_rows(inv: SynthInvoice, thousands: str) -> list[list[str]]:
    return [
        [
            fmt_rate(r.rate),
            fmt_money(r.base, thousands=thousands, symbol=False),
            fmt_money(r.vat, thousands=thousands, symbol=False),
        ]
        for r in inv.vat_rows
    ]


def _buyer_lines(inv: SynthInvoice) -> list[str]:
    if inv.buyer.address:
        return [inv.buyer.name, inv.buyer.address, f"NIF: {inv.buyer.nif}"]
    return ["Consumidor final", f"NIF: {inv.buyer.nif}"]


def _finish(c: Canvas, buf: io.BytesIO) -> bytes:
    c.showPage()
    c.save()
    return buf.getvalue()


# --------------------------------------------------------------------------- layouts


def classic(inv: SynthInvoice) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4)
    width, height = A4
    c.setFont("Helvetica-Bold", 13)
    c.drawString(20 * mm, height - 25 * mm, inv.supplier.name)
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, height - 31 * mm, inv.supplier.address)
    c.drawString(20 * mm, height - 36 * mm, f"Contribuinte n.º {inv.supplier.nif}")

    c.setFont("Helvetica-Bold", 16)
    c.drawRightString(width - 20 * mm, height - 25 * mm, inv.doc_label.upper())
    c.setFont("Helvetica", 9)
    info = [f"N.º {inv.doc_number}", f"Data: {fmt_date(inv.issue_date, 'dmy-')}"]
    if inv.due_date:
        info.append(f"Vencimento: {fmt_date(inv.due_date, 'dmy-')}")
    for i, text in enumerate(info):
        c.drawRightString(width - 20 * mm, height - (32 + 5 * i) * mm, text)

    c.rect(110 * mm, height - 72 * mm, 80 * mm, 26 * mm)
    c.setFont("Helvetica", 7)
    c.drawString(113 * mm, height - 50 * mm, "Exmo.(s) Sr.(s)")
    c.setFont("Helvetica", 9)
    for i, text in enumerate(_buyer_lines(inv)):
        c.drawString(113 * mm, height - (56 + 5 * i) * mm, text[:52])

    header = ["Descrição", "Qtd.", "Un.", "Preço Unit.", "Desc.", "IVA", "Total"]
    table = Table(
        [header, *_line_rows(inv, ".")],
        colWidths=[66 * mm, 15 * mm, 10 * mm, 22 * mm, 16 * mm, 14 * mm, 27 * mm],
    )
    table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
                ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ]
        )
    )
    _, th = table.wrapOn(c, width, height)
    table_top = height - 82 * mm
    table.drawOn(c, 20 * mm, table_top - th)

    y = table_top - th - 10 * mm
    vat = Table(
        [["Taxa", "Incidência", "IVA"], *_vat_rows(inv, ".")], colWidths=[18 * mm, 28 * mm, 24 * mm]
    )
    vat.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), "Helvetica", 8),
                ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.black),
                ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
            ]
        )
    )
    _, vh = vat.wrapOn(c, width, height)
    vat.drawOn(c, 20 * mm, y - vh)

    totals = [
        ("Total Ilíquido", fmt_money(inv.net_total)),
        ("Total IVA", fmt_money(inv.tax_total)),
        ("Total a Pagar (EUR)", fmt_money(inv.gross_total)),
    ]
    for i, (label, value) in enumerate(totals):
        c.setFont("Helvetica-Bold" if i == 2 else "Helvetica", 10 if i == 2 else 9)
        c.drawString(130 * mm, y - (5 + 6 * i) * mm, label)
        c.drawRightString(width - 20 * mm, y - (5 + 6 * i) * mm, value)
    if inv.payment_terms:
        c.setFont("Helvetica", 8)
        c.drawString(130 * mm, y - 26 * mm, f"Condições: {inv.payment_terms}")

    _draw_qr(c, inv, 20 * mm, 28 * mm)
    c.setFont("Helvetica", 7)
    for i, note in enumerate(inv.notes):
        c.drawString(60 * mm, 50 * mm - i * 4 * mm, note)
    c.drawString(20 * mm, 12 * mm, _footer(inv))
    return _finish(c, buf)


def modern(inv: SynthInvoice) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4)
    width, height = A4
    teal = colors.HexColor("#0f4c5c")
    c.setFillColor(teal)
    c.rect(0, height - 38 * mm, width, 38 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.circle(25 * mm, height - 19 * mm, 9 * mm, stroke=0, fill=1)
    c.setFillColor(teal)
    c.setFont("Helvetica-Bold", 13)
    initials = "".join(w[0] for w in inv.supplier.name.split()[:2]).upper()
    c.drawCentredString(25 * mm, height - 21 * mm, initials)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(40 * mm, height - 17 * mm, inv.supplier.name)
    c.setFont("Helvetica", 8.5)
    c.drawString(40 * mm, height - 23 * mm, inv.supplier.address)
    c.drawString(40 * mm, height - 28 * mm, f"NIF {inv.supplier.nif}")
    c.setFillColor(colors.black)

    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, height - 50 * mm, f"{inv.doc_label} {inv.doc_number}")
    c.setFont("Helvetica", 9)
    meta = [("Data de emissão", fmt_date(inv.issue_date, "dmy/"))]
    if inv.due_date:
        meta.append(("Data de vencimento", fmt_date(inv.due_date, "dmy/")))
    if inv.payment_terms:
        meta.append(("Pagamento", inv.payment_terms))
    for i, (label, value) in enumerate(meta):
        c.setFillColor(colors.grey)
        c.drawString(20 * mm, height - (58 + 5 * i) * mm, label)
        c.setFillColor(colors.black)
        c.drawString(55 * mm, height - (58 + 5 * i) * mm, value)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(120 * mm, height - 50 * mm, "Cliente")
    c.setFont("Helvetica", 9)
    for i, text in enumerate(_buyer_lines(inv)):
        c.drawString(120 * mm, height - (56 + 5 * i) * mm, text[:48])

    header = ["Artigo", "Quant.", "Un", "Preço", "Desconto", "% IVA", "Valor"]
    rows = [header, *_line_rows(inv, " ")]
    table = Table(rows, colWidths=[68 * mm, 15 * mm, 9 * mm, 20 * mm, 18 * mm, 13 * mm, 27 * mm])
    style = [
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
        ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("BACKGROUND", (0, 0), (-1, 0), teal),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
    ]
    style += [
        ("BACKGROUND", (0, i), (-1, i), colors.HexColor("#eef4f5")) for i in range(2, len(rows), 2)
    ]
    table.setStyle(TableStyle(style))
    _, th = table.wrapOn(c, width, height)
    top = height - 82 * mm
    table.drawOn(c, 20 * mm, top - th)

    y = top - th - 8 * mm
    c.setFont("Helvetica-Bold", 8)
    c.drawString(20 * mm, y, "Resumo de IVA")
    c.setFont("Helvetica", 8)
    for i, (rate, base, vat) in enumerate(_vat_rows(inv, " ")):
        c.drawString(
            20 * mm, y - (5 + 4.5 * i) * mm, f"IVA {rate}: base {base} € — imposto {vat} €"
        )
    labels = [
        ("Subtotal", fmt_money(inv.net_total, thousands=" ")),
        ("IVA", fmt_money(inv.tax_total, thousands=" ")),
        ("TOTAL", fmt_money(inv.gross_total, thousands=" ")),
    ]
    for i, (label, value) in enumerate(labels):
        c.setFont(
            "Helvetica-Bold" if label == "TOTAL" else "Helvetica", 11 if label == "TOTAL" else 9
        )
        c.drawString(135 * mm, y - (2 + 6 * i) * mm, label)
        c.drawRightString(width - 20 * mm, y - (2 + 6 * i) * mm, value)

    _draw_qr(c, inv, width - 50 * mm, 25 * mm)
    c.setFont("Helvetica", 7)
    for i, note in enumerate(inv.notes):
        c.drawString(20 * mm, 40 * mm - i * 4 * mm, note)
    c.drawString(20 * mm, 12 * mm, _footer(inv))
    return _finish(c, buf)


def receipt(inv: SynthInvoice) -> bytes:
    """Narrow till-receipt style (talão), monospaced."""
    page_w = 80 * mm
    line_h = 3.8 * mm
    n = 24 + 2 * len(inv.lines) + len(inv.vat_rows) + len(inv.notes)
    page_h = n * line_h + 50 * mm
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(page_w, page_h))
    y = page_h - 10 * mm

    def center(text: str, font: str = "Courier", size: float = 7.5) -> None:
        nonlocal y
        c.setFont(font, size)
        c.drawCentredString(page_w / 2, y, text[:44])
        y -= line_h

    def left_right(left: str, right: str, font: str = "Courier") -> None:
        nonlocal y
        c.setFont(font, 7.5)
        c.drawString(4 * mm, y, left[:30])
        c.drawRightString(page_w - 4 * mm, y, right)
        y -= line_h

    center(inv.supplier.name, "Courier-Bold", 8)
    for part in inv.supplier.address.split(", "):
        center(part)
    center(f"NIF: {inv.supplier.nif}")
    center("-" * 40)
    center(f"{inv.doc_label} {inv.doc_number}", "Courier-Bold")
    center(f"Data: {fmt_date(inv.issue_date, 'iso')}")
    if inv.due_date:
        center(f"Vencimento: {fmt_date(inv.due_date, 'iso')}")
    if inv.payment_terms:
        center(inv.payment_terms)
    center(f"Cliente NIF: {inv.buyer.nif}")
    if inv.buyer.address:
        center(inv.buyer.name)
    center("-" * 40)
    for ln in inv.lines:
        left_right(ln.description, fmt_rate(ln.vat_rate))
        detail = f"  {fmt_qty(ln.quantity)} {ln.unit} x {fmt_money(ln.unit_price, symbol=False)}"
        if ln.discount:
            detail += f" -{fmt_money(ln.discount, symbol=False)}"
        left_right(detail, fmt_money(ln.line_total, symbol=False))
    center("-" * 40)
    left_right("Total s/ IVA", fmt_money(inv.net_total))
    for rate, base, vat in _vat_rows(inv, "."):
        left_right(f"IVA {rate} s/ {base}", vat)
    left_right("Total IVA", fmt_money(inv.tax_total))
    left_right("TOTAL", fmt_money(inv.gross_total), "Courier-Bold")
    for note in inv.notes:
        center(note, size=6)
    y -= 2 * mm
    _draw_qr(c, inv, (page_w - 30 * mm) / 2, y - 30 * mm)
    c.setFont("Courier", 5.5)
    c.drawCentredString(page_w / 2, 6 * mm, _footer(inv))
    return _finish(c, buf)


def minimal(inv: SynthInvoice) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=A4)
    width, height = A4
    c.setFont("Times-Bold", 14)
    c.drawString(20 * mm, height - 22 * mm, inv.supplier.name)
    c.setFont("Times-Roman", 10)
    c.drawString(20 * mm, height - 28 * mm, f"{inv.supplier.address} | NIPC {inv.supplier.nif}")
    _draw_qr(c, inv, width - 48 * mm, height - 50 * mm, 28 * mm)

    c.setFont("Times-Bold", 12)
    c.drawString(20 * mm, height - 42 * mm, f"{inv.doc_label} n.º {inv.doc_number}")
    c.setFont("Times-Roman", 10)
    fields = [
        ("Data", fmt_date(inv.issue_date, "iso")),
        ("Vencimento", fmt_date(inv.due_date, "iso") if inv.due_date else "—"),
        ("Cliente", inv.buyer.name),
        ("NIF Cliente", inv.buyer.nif),
    ]
    if inv.buyer.address:
        fields.append(("Morada", inv.buyer.address))
    if inv.payment_terms:
        fields.append(("Condições de pagamento", inv.payment_terms))
    for i, (label, value) in enumerate(fields):
        c.drawString(20 * mm, height - (50 + 5 * i) * mm, f"{label}: {value}")

    header = ["Descrição", "Qtd", "Un", "P. Unit.", "Desc.", "Taxa IVA", "Total Líq."]
    table = Table(
        [header, *_line_rows(inv, ".")],
        colWidths=[64 * mm, 14 * mm, 10 * mm, 22 * mm, 16 * mm, 18 * mm, 26 * mm],
    )
    table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, 0), "Times-Bold", 9),
                ("FONT", (0, 1), (-1, -1), "Times-Roman", 9),
                ("LINEABOVE", (0, 0), (-1, 0), 0.8, colors.black),
                ("LINEBELOW", (0, 0), (-1, 0), 0.4, colors.black),
                ("LINEBELOW", (0, -1), (-1, -1), 0.8, colors.black),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ]
        )
    )
    _, th = table.wrapOn(c, width, height)
    top = height - (58 + 5 * len(fields)) * mm
    table.drawOn(c, 20 * mm, top - th)
    y = top - th - 8 * mm
    c.setFont("Times-Roman", 10)
    for rate, base, vat in _vat_rows(inv, "."):
        c.drawString(20 * mm, y, f"Incidência {rate}: {base} €   IVA: {vat} €")
        y -= 5 * mm
    y -= 3 * mm
    c.drawRightString(width - 20 * mm, y, f"Valor líquido: {fmt_money(inv.net_total)}")
    c.drawRightString(width - 20 * mm, y - 5 * mm, f"IVA: {fmt_money(inv.tax_total)}")
    c.setFont("Times-Bold", 12)
    c.drawRightString(width - 20 * mm, y - 12 * mm, f"Total: {fmt_money(inv.gross_total)}")
    c.setFont("Times-Roman", 8)
    for i, note in enumerate(inv.notes):
        c.drawString(20 * mm, 24 * mm + i * 4 * mm, note)
    c.drawString(20 * mm, 14 * mm, _footer(inv))
    return _finish(c, buf)


LAYOUTS: dict[str, Layout] = {
    "classic": classic,
    "modern": modern,
    "receipt": receipt,
    "minimal": minimal,
}
