"""Run the deterministic validation on the synthetic dataset: QR decoded from the
document itself + perfect extraction (ground truth). Clean invoices must be
auto-approved, every injected error (except duplicates, which need the database)
must be caught."""

from datetime import date
from pathlib import Path

from core.extraction.normalize import normalize
from core.qr.decoder import find_fiscal_qr
from core.validation.engine import ValidationPolicy, make_context, run_validation
from eval.generator.dataset import load_ground_truth


def test_validation_on_synthetic_dataset(synthetic_dir: Path) -> None:
    truths = load_ground_truth(synthetic_dir)
    errors_seen = set()
    for t in truths:
        payload = find_fiscal_qr((synthetic_dir / t.file).read_bytes())
        ctx = make_context(
            payload, normalize(t.extraction), today=date.today(), policy=ValidationPolicy()
        )
        report = run_validation(ctx)
        if t.injected_error in (None, "duplicate"):
            assert report.auto_approve, (t.id, report.summary())
        else:
            errors_seen.add(t.injected_error)
            assert not report.auto_approve, (t.id, t.injected_error)
    assert len(errors_seen) >= 4
