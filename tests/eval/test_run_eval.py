from decimal import Decimal
from pathlib import Path

from core.extraction.llm import ExtractionInput, ExtractionResult, FakeExtractor
from core.extraction.normalize import NormalizedLine
from core.validation.engine import ValidationPolicy
from eval.metrics import line_score, percentile, values_equal
from eval.run_eval import (
    README_TABLE_HEADER,
    CachedExtractor,
    evaluate,
    results_table,
    update_readme,
)

D = Decimal


def line(desc: str, total: str, rate: str = "23") -> NormalizedLine:
    return NormalizedLine(desc, D("1"), "un", D(total), None, D(rate), D(total))


def test_values_equal() -> None:
    assert values_equal(D("1.00"), D("1.004"))
    assert not values_equal(D("1.00"), D("1.01"))
    assert values_equal(" Exemplo  LDA", "exemplo lda")
    assert values_equal(None, None)
    assert not values_equal(None, "x")


def test_line_score_alignment_ignores_order() -> None:
    expected = [line("Café", "0.70"), line("Água", "1.00")]
    assert line_score(expected, list(reversed(expected))).accuracy == 1.0
    assert line_score(expected, expected[:1]).accuracy == 0.5
    wrong_total = [line("Café", "0.70"), line("Água", "9.00")]
    assert line_score(expected, wrong_total).accuracy == 0.8


def test_percentile() -> None:
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 50) == 3.0
    assert percentile([], 95) is None


def test_evaluate_with_perfect_extraction(synthetic_dir: Path) -> None:
    results, summary = evaluate(
        synthetic_dir, FakeExtractor(synthetic_dir), None, policy=ValidationPolicy(), workers=2
    )
    assert summary["documents"] == 30
    assert summary["header_accuracy"] == 1.0
    assert summary["line_accuracy"] == 1.0
    assert summary["false_auto_approvals"] == 0
    assert summary["error_recall"] == 1.0
    assert summary["qr_decode_rate"] == 1.0
    if summary["duplicate_recall"] is not None:
        assert summary["duplicate_recall"] == 1.0
    assert {r.status for r in results} <= {"auto_approved", "needs_review", "duplicate"}


def test_evaluate_catches_simulated_llm_errors(synthetic_dir: Path) -> None:
    _, summary = evaluate(
        synthetic_dir,
        FakeExtractor(synthetic_dir, error_rate=0.5),
        None,
        policy=ValidationPolicy(),
    )
    assert summary["header_accuracy"] < 1.0
    assert summary["false_auto_approvals"] == 0


def test_update_readme(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(f"# X\n\n{README_TABLE_HEADER}\n|---|---|---|\n| a | b | — |\n\n## Next\n")
    summary = {
        "header_accuracy": 0.99, "line_accuracy": 0.95, "auto_approval_rate": 0.8,
        "auto_approval_rate_clean": 0.9, "false_auto_approval_rate": 0.0,
        "false_auto_approvals": 0, "documents": 10, "throughput_per_min": 12.0,
        "cost_per_invoice_usd": 0.03, "latency_p95_s": 4.2,
    }  # fmt: skip
    update_readme(readme, results_table(summary), "test run")
    update_readme(readme, results_table(summary), "second run")
    text = readme.read_text()
    assert text.count(README_TABLE_HEADER) == 1
    assert "99.0%" in text
    assert "_Last evaluation: second run_" in text
    assert "test run" not in text
    assert text.rstrip().endswith("## Next")


def test_extraction_cache_replays_results(synthetic_dir: Path, tmp_path: Path) -> None:
    calls = 0
    inner = FakeExtractor(synthetic_dir)

    class Counting:
        name = inner.name

        def extract(self, item: ExtractionInput) -> ExtractionResult:
            nonlocal calls
            calls += 1
            return inner.extract(item)

    cached = CachedExtractor(Counting(), tmp_path / "cache")
    first, _ = evaluate(synthetic_dir, cached, None, policy=ValidationPolicy(), limit=4, workers=1)
    second, _ = evaluate(synthetic_dir, cached, None, policy=ValidationPolicy(), limit=4, workers=1)
    assert calls == 4
    assert [r.status for r in first] == [r.status for r in second]
    assert [r.header_accuracy for r in first] == [r.header_accuracy for r in second]


def test_consumer_final_nif_equals_no_nif() -> None:
    from dataclasses import replace

    from core.extraction.normalize import NormalizedInvoice
    from eval.metrics import critical_errors, header_score

    truth = NormalizedInvoice(buyer_nif="999999990", gross_total=D("10.00"))
    assert critical_errors(truth, replace(truth, buyer_nif=None)) == []
    assert header_score(truth, replace(truth, buyer_nif=None)).wrong_fields == []
    assert critical_errors(truth, replace(truth, buyer_nif="123456789")) == ["buyer_nif"]
