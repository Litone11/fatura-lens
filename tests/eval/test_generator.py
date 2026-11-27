import random
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from core.nif import is_valid_nif
from core.qr.decoder import find_fiscal_qr
from core.qr.parser import parse_qr
from core.vat import get_vat_table
from eval.generator.builder import ERROR_TYPES, InvoiceFactory
from eval.generator.dataset import ALL_LAYOUTS, generate_dataset, load_ground_truth
from eval.generator.render import fmt_money

TODAY = date(2026, 11, 27)


def factory(seed: int = 3) -> InvoiceFactory:
    return InvoiceFactory(get_vat_table(), random.Random(seed), n_suppliers=10, today=TODAY)


def test_fmt_money() -> None:
    assert fmt_money(Decimal("1234567.5")) == "1.234.567,50 €"
    assert fmt_money(Decimal("0.05"), thousands=" ", symbol=False) == "0,05"
    assert fmt_money(Decimal("-12.3")) == "-12,30 €"


def test_clean_invoice_arithmetic_and_qr() -> None:
    f = factory()
    for _ in range(50):
        inv = f.invoice()
        assert sum(ln.line_total for ln in inv.lines) == inv.net_total
        assert sum(r.base for r in inv.vat_rows) == inv.net_total
        assert inv.net_total + inv.tax_total == inv.gross_total
        assert inv.issue_date < TODAY
        assert is_valid_nif(inv.supplier.nif)
        assert inv.qr_payload is not None
        qr = parse_qr(inv.qr_payload)
        assert qr.gross_total == inv.gross_total
        assert qr.total_taxes == inv.tax_total
        assert qr.total_taxable == inv.net_total
        assert qr.atcud == inv.atcud
        assert qr.doc_id == inv.doc_number
        allowed = get_vat_table().allowed_rates(inv.region, inv.issue_date)
        assert {ln.vat_rate for ln in inv.lines} <= allowed


@pytest.mark.parametrize("error", [e for e in ERROR_TYPES if e != "duplicate"])
def test_injected_errors(error: str) -> None:
    inv = factory(11).invoice(error)
    qr = parse_qr(inv.qr_payload) if inv.qr_payload else None
    lines_sum = sum(ln.line_total for ln in inv.lines)
    match error:
        case "invalid_issuer_nif":
            assert not is_valid_nif(inv.supplier.nif)
            assert qr is not None
            assert qr.issuer_nif == inv.supplier.nif
        case "future_date":
            assert inv.issue_date > TODAY
        case "wrong_vat_rate":
            allowed = get_vat_table().allowed_rates(inv.region, inv.issue_date)
            assert any(ln.vat_rate not in allowed for ln in inv.lines)
        case "printed_total_mismatch":
            assert qr is not None
            assert qr.gross_total != inv.gross_total
        case "line_sum_mismatch":
            assert lines_sum != inv.net_total
        case "qr_buyer_mismatch":
            assert qr is not None
            assert qr.buyer_nif != inv.buyer.nif
        case "missing_qr":
            assert inv.qr_payload is None


@pytest.mark.parametrize("layout", sorted(ALL_LAYOUTS))
def test_layouts_render_pdf_with_readable_qr(layout: str) -> None:
    inv = factory(5).invoice()
    pdf = ALL_LAYOUTS[layout](inv)
    assert pdf.startswith(b"%PDF")
    assert find_fiscal_qr(pdf) == inv.qr_payload


def test_dataset_is_deterministic(tmp_path: Path) -> None:
    a = generate_dataset(6, tmp_path / "a", get_vat_table(), seed=99, today=TODAY)
    b = generate_dataset(6, tmp_path / "b", get_vat_table(), seed=99, today=TODAY)
    assert [t.extraction for t in a] == [t.extraction for t in b]
    assert [t.qr_payload for t in a] == [t.qr_payload for t in b]


def test_dataset_ground_truth(synthetic_dir: Path) -> None:
    truths = load_ground_truth(synthetic_dir)
    assert len(truths) == 30
    assert (synthetic_dir / "manifest.json").exists()
    statuses = {t.expected_status for t in truths}
    assert "auto_approved" in statuses
    assert "needs_review" in statuses
    for t in truths:
        assert (synthetic_dir / t.file).exists()
        if t.injected_error == "duplicate":
            assert t.duplicate_of is not None
            assert t.expected_status == "duplicate"


def test_decoder_reads_every_generated_qr(synthetic_dir: Path) -> None:
    """End-to-end check of the deterministic path, including degraded scans."""
    for t in load_ground_truth(synthetic_dir):
        data = (synthetic_dir / t.file).read_bytes()
        assert find_fiscal_qr(data) == t.qr_payload, (t.id, t.variant, t.layout)


def test_styled_layouts_vary_but_keep_values() -> None:
    from eval.generator.styled import Style

    styles = {Style.draw(random.Random(seed)).labels["gross"] for seed in range(40)}
    assert len(styles) > 2
    # the style drawn for a given seed is reproducible (PDF bytes embed a timestamp)
    assert Style.draw(random.Random(1)).labels == Style.draw(random.Random(1)).labels


def test_dataset_layout_selection(tmp_path: Path) -> None:
    truths = generate_dataset(
        8, tmp_path, get_vat_table(), seed=5, today=TODAY, layouts=("boxed",), receipt_rate=0,
        id_prefix="boxed",
    )  # fmt: skip
    assert {t.layout for t in truths if t.injected_error != "duplicate"} == {"boxed"}
    assert all(t.id.startswith("boxed_") for t in truths)
    assert len(load_ground_truth(tmp_path)) == 8
