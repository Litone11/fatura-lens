"""Evaluate the full pipeline on a synthetic dataset and report the README metrics.

    python -m eval.run_eval --data data/synthetic --provider fake
    python -m eval.run_eval --data data/synthetic --provider anthropic --limit 20 --max-cost 2

Documents are parsed/extracted concurrently; validation (duplicates, supplier history)
then runs in dataset order, in memory, with exactly the same rules and decision logic as
the production pipeline. No database or API is needed.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from core.anomalies import SupplierHistory
from core.documents import sha256_hex
from core.duplicates import DocumentKey, find_duplicates
from core.extraction.llm import ExtractionError, ExtractionInput, ExtractionResult, Extractor
from core.extraction.normalize import normalize
from core.extraction.parsing import DocumentParser, ParsedDocument, ParsingError
from core.extraction.schemas import ExtractedInvoice
from core.qr.decoder import find_fiscal_qr
from core.settings import Settings, get_settings
from core.validation.engine import (
    ValidationPolicy,
    decide,
    get_policy,
    make_context,
    run_validation,
)
from eval.generator.dataset import GroundTruth, load_ground_truth
from eval.metrics import critical_errors, header_score, line_score, percentile

README_TABLE_HEADER = "| Metric | Target | Result |"


@dataclass
class DocResult:
    id: str
    variant: str
    layout: str
    injected_error: str | None
    expected_status: str
    status: str = "failed"
    header_accuracy: float | None = None
    line_accuracy: float | None = None
    wrong_fields: list[str] = field(default_factory=list)
    wrong_values: dict[str, list[str | None]] = field(default_factory=dict)  # [expected, read]
    critical_errors: list[str] = field(default_factory=list)
    failed_checks: list[str] = field(default_factory=list)
    latency_s: float = 0.0
    parse_s: float = 0.0
    llm_s: float = 0.0
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    qr_decoded: bool = False
    error: str | None = None

    @property
    def false_auto_approval(self) -> bool:
        return self.status == "auto_approved" and (
            self.expected_status != "auto_approved" or bool(self.critical_errors)
        )


@dataclass
class _Extracted:
    truth: GroundTruth
    qr_payload: str | None
    extraction: ExtractionResult | None
    latency_s: float
    error: str | None
    parse_s: float = 0.0
    llm_s: float = 0.0
    document_text: str | None = None


class CachedExtractor:
    """Stores extractions by document hash, so a change to the validation rules can be
    re-scored without calling the model again (use one directory per model)."""

    def __init__(self, inner: Extractor, cache_dir: Path) -> None:
        self.inner = inner
        self.name = inner.name
        self.cache_dir = cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)

    def extract(self, item: ExtractionInput) -> ExtractionResult:
        path = self.cache_dir / f"{item.sha256}.json"
        if path.exists():
            raw = json.loads(path.read_text())
            invoice = ExtractedInvoice.model_validate(raw.pop("invoice"))
            raw["cost_usd"] = Decimal(raw["cost_usd"])
            return ExtractionResult(invoice=invoice, normalized=normalize(invoice), **raw)
        result = self.inner.extract(item)
        payload: dict[str, Any] = {
            f.name: getattr(result, f.name)
            for f in fields(result)
            if f.name not in ("invoice", "normalized")
        }
        payload["invoice"] = result.invoice.model_dump(mode="json")
        path.write_text(json.dumps(payload, default=str))
        return result


def _str(value: object) -> str | None:
    return None if value is None else str(value)


def _extract_one(
    truth: GroundTruth,
    data_dir: Path,
    parser: DocumentParser | None,
    parser_lock: threading.Lock,
    extractor: Extractor,
) -> _Extracted:
    started = time.perf_counter()
    data = (data_dir / truth.file).read_bytes()
    qr_payload = find_fiscal_qr(data)
    qr_s = time.perf_counter() - started
    parsed: ParsedDocument | None = None
    parse_s = 0.0
    if parser is not None:
        t0 = time.perf_counter()
        with parser_lock:
            try:
                parsed = parser.parse(data, truth.file)
            except ParsingError:
                parsed = None
        # a cache hit reports the original parse time so latency stays realistic
        parse_s = parsed.seconds if parsed and parsed.seconds else time.perf_counter() - t0
    error = None
    extraction = None
    t1 = time.perf_counter()
    try:
        extraction = extractor.extract(ExtractionInput(data, sha256_hex(data), truth.file, parsed))
    except ExtractionError as exc:
        error = str(exc)
    # the extractor's own timing, so cached extractions keep their original latency
    llm_s = extraction.latency_ms / 1000 if extraction and extraction.latency_ms else 0.0
    llm_s = llm_s or time.perf_counter() - t1
    return _Extracted(
        truth,
        qr_payload,
        extraction,
        qr_s + parse_s + llm_s,
        error,
        parse_s,
        llm_s,
        parsed.markdown if parsed is not None else None,
    )


def evaluate(
    data_dir: Path,
    extractor: Extractor,
    parser: DocumentParser | None,
    *,
    policy: ValidationPolicy | None = None,
    limit: int | None = None,
    workers: int = 4,
    max_cost: float | None = None,
    today: date | None = None,
) -> tuple[list[DocResult], dict[str, Any]]:
    truths = load_ground_truth(data_dir)[:limit]
    policy = policy or get_policy()
    today = today or date.today()
    lock = threading.Lock()

    started = time.perf_counter()
    extracted: dict[str, _Extracted] = {}
    spent = 0.0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(_extract_one, t, data_dir, parser, lock, extractor) for t in truths]
        for future in futures:
            done = future.result()
            extracted[done.truth.id] = done
            if done.extraction is not None:
                spent += float(done.extraction.cost_usd)
            if max_cost is not None and spent > max_cost:
                for pending in futures:
                    pending.cancel()
                print(f"Stopping: cost budget of ${max_cost:.2f} exceeded (${spent:.2f})")
                break
    wall_s = time.perf_counter() - started

    results: list[DocResult] = []
    seen: list[DocumentKey] = []
    approved_by_nif: dict[str, list[Decimal]] = defaultdict(list)
    known_nifs: set[str] = set()
    for index, truth in enumerate(truths):
        item = extracted.get(truth.id)
        if item is None:
            continue
        result = DocResult(
            id=truth.id,
            variant=truth.variant,
            layout=truth.layout,
            injected_error=truth.injected_error,
            expected_status=truth.expected_status,
            latency_s=round(item.latency_s, 3),
            parse_s=round(item.parse_s, 3),
            llm_s=round(item.llm_s, 3),
            qr_decoded=item.qr_payload == truth.qr_payload and item.qr_payload is not None,
            error=item.error,
        )
        normalized = item.extraction.normalized if item.extraction else None
        if item.extraction is not None and normalized is not None:
            expected = normalize(truth.extraction)
            header = header_score(expected, normalized)
            result.header_accuracy = header.accuracy
            result.wrong_fields = header.wrong_fields
            result.wrong_values = {
                name: [_str(getattr(expected, name)), _str(getattr(normalized, name))]
                for name in header.wrong_fields
            }
            result.line_accuracy = line_score(expected.lines, normalized.lines).accuracy
            result.critical_errors = critical_errors(expected, normalized)
            result.cost_usd = float(item.extraction.cost_usd)
            result.input_tokens = item.extraction.input_tokens + item.extraction.cache_read_tokens
            result.output_tokens = item.extraction.output_tokens

        ctx = make_context(
            item.qr_payload,
            normalized,
            today=today,
            policy=policy,
            document_text=item.document_text,
        )
        supplier_nif = (
            ctx.qr.issuer_nif if ctx.qr else (normalized.supplier_nif if normalized else None)
        )
        if supplier_nif:
            ctx.supplier_history = SupplierHistory(
                known=supplier_nif in known_nifs, gross_totals=approved_by_nif[supplier_nif]
            )
        key = _key(index, truth, ctx.qr, normalized, supplier_nif)
        ctx.duplicates = find_duplicates(
            key,
            seen,
            window_days=policy.duplicates.window_days,
            name_threshold=policy.duplicates.name_threshold,
        )
        report = run_validation(ctx)
        result.status = decide(report, ctx.duplicates)
        result.failed_checks = [r.check_name for r in report.blocking_failures]
        results.append(result)

        seen.append(key)
        if supplier_nif:
            known_nifs.add(supplier_nif)
            if result.status == "auto_approved" and key.gross_total is not None:
                approved_by_nif[supplier_nif].append(key.gross_total)
    return results, summarize(results, wall_s)


def _key(
    index: int, truth: GroundTruth, qr: Any, normalized: Any, supplier_nif: str | None
) -> DocumentKey:
    return DocumentKey(
        invoice_id=index + 1,
        file_sha256=truth.sha256,
        supplier_nif=supplier_nif,
        supplier_name=normalized.supplier_name if normalized else None,
        atcud=qr.atcud if qr else (normalized.atcud if normalized else None),
        doc_number=qr.doc_id if qr else (normalized.doc_number if normalized else None),
        gross_total=qr.gross_total if qr else (normalized.gross_total if normalized else None),
        issue_date=qr.doc_date if qr else (normalized.issue_date if normalized else None),
    )


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summarize(results: list[DocResult], wall_s: float) -> dict[str, Any]:
    n = len(results)
    auto = [r for r in results if r.status == "auto_approved"]
    clean = [r for r in results if r.expected_status == "auto_approved"]
    injected = [r for r in results if r.injected_error not in (None, "duplicate")]
    dups = [r for r in results if r.injected_error == "duplicate"]
    latencies = [r.latency_s for r in results]
    summary: dict[str, Any] = {
        "documents": n,
        "header_accuracy": _mean(
            [r.header_accuracy for r in results if r.header_accuracy is not None]
        ),
        "line_accuracy": _mean([r.line_accuracy for r in results if r.line_accuracy is not None]),
        "auto_approval_rate": len(auto) / n if n else None,
        "auto_approval_rate_clean": (
            sum(r.status == "auto_approved" for r in clean) / len(clean) if clean else None
        ),
        "false_auto_approvals": sum(r.false_auto_approval for r in results),
        "false_auto_approval_rate": (
            sum(r.false_auto_approval for r in auto) / len(auto) if auto else None
        ),
        "status_accuracy": sum(r.status == r.expected_status for r in results) / n if n else None,
        "error_recall": (
            sum(r.status != "auto_approved" for r in injected) / len(injected) if injected else None
        ),
        "duplicate_recall": sum(r.status == "duplicate" for r in dups) / len(dups)
        if dups
        else None,
        "qr_decode_rate": (
            sum(r.qr_decoded for r in results if r.injected_error != "missing_qr")
            / max(1, sum(r.injected_error != "missing_qr" for r in results))
        ),
        "extraction_failures": sum(r.error is not None for r in results),
        "throughput_per_min": n / wall_s * 60 if wall_s > 0 else None,
        "cost_per_invoice_usd": _mean([r.cost_usd for r in results]),
        "total_cost_usd": sum(r.cost_usd for r in results),
        "latency_p50_s": percentile(latencies, 50),
        "latency_p95_s": percentile(latencies, 95),
        "parse_p50_s": percentile([r.parse_s for r in results], 50),
        "llm_p50_s": percentile([r.llm_s for r in results], 50),
        "llm_p95_s": percentile([r.llm_s for r in results], 95),
        "output_tokens_mean": _mean([float(r.output_tokens) for r in results]),
        "wall_time_s": wall_s,
        "blocking_checks": dict(
            Counter(c for r in results for c in r.failed_checks).most_common(15)
        ),
        "by_variant": {},
    }
    for variant in sorted({r.variant for r in results}):
        subset = [r for r in results if r.variant == variant]
        summary["by_variant"][variant] = {
            "documents": len(subset),
            "header_accuracy": _mean(
                [r.header_accuracy for r in subset if r.header_accuracy is not None]
            ),
            "auto_approval_rate": sum(r.status == "auto_approved" for r in subset) / len(subset),
        }
    return summary


def _pct(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def results_table(summary: dict[str, Any]) -> list[str]:
    fa = summary["false_auto_approval_rate"]
    rows = [
        ("Field-level accuracy (header fields)", "≥ 98%", _pct(summary["header_accuracy"])),
        ("Line-item accuracy", "≥ 90%", _pct(summary["line_accuracy"])),
        (
            "Auto-approval rate",
            "≥ 80%",
            f"{_pct(summary['auto_approval_rate_clean'])} of clean "
            f"invoices ({_pct(summary['auto_approval_rate'])} of all)",
        ),
        (
            "False auto-approvals (wrong data approved)",
            "< 0.5%",
            f"{_pct(fa, 2)} ({summary['false_auto_approvals']} of {summary['documents']})",
        ),
        ("Throughput", "—", f"{summary['throughput_per_min']:.1f} invoices/min"),
        ("Cost per invoice", "—", f"${summary['cost_per_invoice_usd'] or 0:.4f}"),
        ("p95 latency", "—", f"{summary['latency_p95_s']:.1f} s"),
    ]
    return [README_TABLE_HEADER, "|---|---|---|", *(f"| {a} | {b} | {c} |" for a, b, c in rows)]


def update_readme(readme: Path, table: list[str], note: str) -> None:
    lines = readme.read_text().splitlines()
    start = lines.index(README_TABLE_HEADER)
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    if end < len(lines) - 1 and lines[end + 1].startswith("_Last evaluation:"):
        del lines[end : end + 2]
    lines[start:end] = [*table, "", f"_Last evaluation: {note}_"]
    readme.write_text("\n".join(lines) + "\n")


def build(
    provider: Literal["fake", "anthropic", "local"],
    parser_name: str,
    settings: Settings,
    data: Path,
    cache_dir: Path | None,
) -> tuple[Extractor, DocumentParser | None]:
    from core.extraction.llm import AnthropicExtractor, FakeExtractor

    extractor: Extractor
    if provider == "fake":
        extractor = FakeExtractor(data, settings.fake_error_rate)
    elif provider == "local":
        from core.extraction.local import LocalExtractor

        extractor = LocalExtractor(settings)
    else:
        extractor = AnthropicExtractor(settings)
    parser: DocumentParser | None = None
    if parser_name == "docling":
        from core.extraction.parsing import CachedParser, get_parser

        parser = CachedParser(get_parser, cache_dir) if cache_dir else get_parser()
    return extractor, parser


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--data", type=Path, default=Path("data/synthetic"))
    ap.add_argument("--provider", choices=["fake", "anthropic", "local"], default="fake")
    ap.add_argument("--parser", choices=["docling", "none"], default=None,
                    help="default: docling for real providers, none for fake")  # fmt: skip
    ap.add_argument("--parse-cache", type=Path, default=None,
                    help="default: <data>/.parsed; 'none' disables")  # fmt: skip
    ap.add_argument("--local-url", default=None)
    ap.add_argument("--local-api", choices=["ollama", "openai"], default=None)
    ap.add_argument("--llm-input", choices=["text", "text+image"], default=None)
    ap.add_argument("--local-mode", choices=["constrained", "schema_prompt", "plain"],
                    default=None, help="local: how the output format is enforced")  # fmt: skip
    ap.add_argument("--fake-error-rate", type=float, default=None)
    ap.add_argument("--extraction-cache", type=Path, default=None,
                    help="store extractions here (one directory per model) to re-score "
                    "validation changes without calling the model again")  # fmt: skip
    ap.add_argument("--model", default=None)
    ap.add_argument("--effort", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-cost", type=float, default=5.0, help="USD budget for real providers")
    ap.add_argument("--out", type=Path, default=Path("eval/results"))
    ap.add_argument("--update-readme", action="store_true")
    ap.add_argument(
        "--fail-on-false-approvals",
        action="store_true",
        help="exit with status 1 if any wrong invoice was auto-approved (CI gate)",
    )
    args = ap.parse_args(argv)

    overrides: dict[str, Any] = {"llm_provider": args.provider}
    if args.model:
        overrides["llm_model"] = args.model
    if args.effort:
        overrides["llm_effort"] = args.effort
    if args.fake_error_rate is not None:
        overrides["fake_error_rate"] = args.fake_error_rate
    if args.local_url:
        overrides["local_llm_url"] = args.local_url
    if args.local_api:
        overrides["local_llm_api"] = args.local_api
    if args.llm_input:
        overrides["llm_input"] = args.llm_input
    elif args.provider == "local":
        overrides["llm_input"] = "text"
    if args.local_mode:
        overrides["local_llm_mode"] = args.local_mode
    settings = get_settings().model_copy(update=overrides)
    parser_name = args.parser or ("none" if args.provider == "fake" else "docling")
    cache_dir = (
        None if str(args.parse_cache) == "none" else (args.parse_cache or args.data / ".parsed")
    )
    extractor, parser = build(args.provider, parser_name, settings, args.data, cache_dir)
    if args.extraction_cache:
        extractor = CachedExtractor(extractor, args.extraction_cache)

    results, summary = evaluate(
        args.data, extractor, parser, limit=args.limit, workers=args.workers,
        max_cost=args.max_cost if args.provider == "anthropic" else None,
    )  # fmt: skip
    model = settings.llm_model if args.provider != "fake" else "fake"
    safe_model = model.replace("/", "_").replace(":", "-")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    config = {
        "provider": args.provider, "model": model, "effort": settings.llm_effort,
        "parser": parser_name, "llm_input": settings.llm_input, "data": str(args.data),
        "local_api": settings.local_llm_api if args.provider == "local" else None,
        "local_mode": settings.local_llm_mode if args.provider == "local" else None,
        "fake_error_rate": settings.fake_error_rate if args.provider == "fake" else None,
    }  # fmt: skip
    args.out.mkdir(parents=True, exist_ok=True)
    out_file = args.out / f"{stamp}_{args.provider}_{safe_model}.json"
    out_file.write_text(
        json.dumps(
            {"config": config, "summary": summary, "documents": [asdict(r) for r in results]},
            indent=2,
            default=str,
        )
    )
    table = results_table(summary)
    note = (
        f"{summary['documents']} synthetic invoices, provider={args.provider}, model={model}, "
        f"parser={parser_name}, {datetime.now(UTC).date().isoformat()}"
    )
    (args.out / "latest.md").write_text(
        "\n".join(
            [
                *table,
                "",
                f"_{note}_",
                "",
                "```json",
                json.dumps(summary, indent=2, default=str),
                "```",
            ]
        )
        + "\n"
    )
    print("\n".join(table))
    print(f"\n{note}\nDetails: {out_file}")
    print(f"Status accuracy {_pct(summary['status_accuracy'])}, error recall "
          f"{_pct(summary['error_recall'])}, duplicate recall {_pct(summary['duplicate_recall'])}, "
          f"QR decode {_pct(summary['qr_decode_rate'])}")  # fmt: skip
    if args.update_readme:
        update_readme(Path("README.md"), table, note)
        print("README metrics table updated.")
    if args.fail_on_false_approvals and summary["false_auto_approvals"]:
        raise SystemExit(f"{summary['false_auto_approvals']} false auto-approval(s)")


if __name__ == "__main__":
    main()
