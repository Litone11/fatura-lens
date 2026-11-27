"""Validation rules. Each rule yields zero (not applicable) or more :class:`CheckResult`s.

Groups:
* ``qr.*``      - the fiscal QR code on its own (presence, syntax, NIFs, arithmetic, rates)
* ``cross.*``   - QR values vs. LLM-extracted values
* ``arith.*``   - arithmetic of the extracted document (lines, totals, VAT summary)
* ``vat.*``     - VAT rates allowed in the fiscal region
* ``extract.*`` - required fields present in the extraction
* ``date.*``, ``duplicate.*``, ``anomaly.*``
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping
from datetime import date
from decimal import Decimal

from core.anomalies import amount_outlier
from core.extraction.grounding import amount_is_printed
from core.nif import CONSUMIDOR_FINAL, is_valid_nif
from core.qr.schema import FiscalQR, FiscalRegion
from core.validation.engine import Rule, ValidationContext
from core.validation.types import CheckResult, Severity

E, W, I = Severity.ERROR, Severity.WARNING, Severity.INFO  # noqa: E741


def _s(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _close(a: Decimal | None, b: Decimal | None, tol: Decimal) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol


def _norm_text(text: str | None) -> str:
    return " ".join((text or "").upper().split())


def _check(
    name: str,
    passed: bool,
    severity: Severity,
    *,
    expected: object = None,
    actual: object = None,
    field: str | None = None,
    message: str | None = None,
) -> CheckResult:
    # messages explain failures; a passed check carries none (they would read as errors)
    return CheckResult(
        name, passed, severity, _s(expected), _s(actual), field, None if passed else message
    )


def _region(ctx: ValidationContext) -> FiscalRegion:
    if ctx.qr and ctx.qr.regions:
        return ctx.qr.regions[0]
    return "PT"


def _doc_date(ctx: ValidationContext) -> date | None:
    if ctx.qr:
        return ctx.qr.doc_date
    return ctx.extracted.issue_date if ctx.extracted else None


# --------------------------------------------------------------------------- QR


def qr_present(ctx: ValidationContext) -> Iterator[CheckResult]:
    yield _check(
        "qr.present",
        ctx.qr_payload is not None,
        E,
        field="qr",
        message=None if ctx.qr_payload else "no fiscal QR code found: nothing to cross-check",
    )
    if ctx.qr_payload is not None:
        errors = "; ".join(str(e) for e in ctx.qr_error.errors) if ctx.qr_error else None
        yield _check("qr.parsable", ctx.qr is not None, E, field="qr", message=errors)


def qr_status(ctx: ValidationContext) -> Iterator[CheckResult]:
    if ctx.qr is None:
        return
    status = ctx.qr.doc_status
    yield _check(
        "qr.document_status",
        status in ("N", "F", "S"),
        E,
        expected="N (normal)",
        actual=status,
        field="doc_status",
        message=None if status != "A" else "document is cancelled (anulado)",
    )


def qr_nifs(ctx: ValidationContext) -> Iterator[CheckResult]:
    if ctx.qr is None:
        return
    yield _check(
        "qr.issuer_nif_valid",
        is_valid_nif(ctx.qr.issuer_nif),
        E,
        actual=ctx.qr.issuer_nif,
        field="supplier_nif",
        message=None if is_valid_nif(ctx.qr.issuer_nif) else "issuer NIF fails the mod-11 check",
    )
    if ctx.qr.buyer_country.upper() == "PT":
        valid = is_valid_nif(ctx.qr.buyer_nif)
        yield _check(
            "qr.buyer_nif_valid",
            valid,
            W,
            actual=ctx.qr.buyer_nif,
            field="buyer_nif",
            message=None if valid else "buyer NIF fails the mod-11 check",
        )


def qr_totals(ctx: ValidationContext) -> Iterator[CheckResult]:
    qr = ctx.qr
    if qr is None:
        return
    tol = ctx.policy.sum_tolerance(3)
    expected_taxes = qr.total_vat + (qr.stamp_duty or 0)
    yield _check(
        "qr.taxes_consistent",
        _close(expected_taxes, qr.total_taxes, tol),
        E,
        expected=expected_taxes,
        actual=qr.total_taxes,
        field="tax_total",
        message="N (total taxes) differs from the sum of VAT and stamp duty in the QR",
    )
    expected_gross = qr.total_taxable + (qr.not_subject_vat or 0) + qr.total_taxes
    yield _check(
        "qr.total_consistent",
        _close(expected_gross, qr.gross_total, tol),
        E,
        expected=expected_gross,
        actual=qr.gross_total,
        field="gross_total",
        message="O (document total) differs from bases + not-subject + taxes in the QR",
    )


def qr_vat_rates(ctx: ValidationContext) -> Iterator[CheckResult]:
    qr = ctx.qr
    if qr is None:
        return
    tol = ctx.policy.sum_tolerance(ctx.line_count or 5)
    for block in qr.vat_blocks:
        if block.region == "0":
            continue
        try:
            rates = ctx.vat.rates(block.region, qr.doc_date).by_type()
        except LookupError as exc:
            yield _check(f"qr.vat_rate.{block.region}", False, E, message=str(exc))
            continue
        for rate_type, base, vat in block.rate_pairs():
            rate = rates[rate_type]
            expected = (base * rate / 100).quantize(Decimal("0.01"))
            yield _check(
                f"qr.vat_rate.{block.region}.{rate_type}",
                _close(expected, vat, tol),
                E,
                expected=expected,
                actual=vat,
                field="vat_summary",
                message=f"{rate_type} rate in {block.region} is {rate}%: VAT on {base} should be "
                f"{expected}",
            )


def date_not_future(ctx: ValidationContext) -> Iterator[CheckResult]:
    doc_date = _doc_date(ctx)
    if doc_date is None:
        return
    yield _check(
        "date.not_future",
        doc_date <= ctx.today,
        E,
        expected=f"<= {ctx.today.isoformat()}",
        actual=doc_date,
        field="issue_date",
        message=None if doc_date <= ctx.today else "document date is in the future",
    )


# --------------------------------------------------------------------------- extraction


def extract_required(ctx: ValidationContext) -> Iterator[CheckResult]:
    ex = ctx.extracted
    if ex is None:
        yield _check("extract.available", False, E, message="LLM extraction unavailable")
        return
    missing = [
        name
        for name, value in (
            ("supplier_nif", ex.supplier_nif),
            ("issue_date", ex.issue_date),
            ("gross_total", ex.gross_total),
            ("doc_number", ex.doc_number),
        )
        if value is None
    ]
    yield _check(
        "extract.required_fields",
        not missing,
        E,
        actual=", ".join(missing) or None,
        message=f"missing: {', '.join(missing)}" if missing else None,
    )
    if ex.supplier_nif and ctx.qr is None:
        yield _check(
            "extract.supplier_nif_valid",
            is_valid_nif(ex.supplier_nif),
            E,
            actual=ex.supplier_nif,
            field="supplier_nif",
        )


def extract_grounded(ctx: ValidationContext) -> Iterator[CheckResult]:
    """The reported gross total must be printed in the document text. A model that
    computes net + VAT instead of reading a (wrong) printed total would otherwise agree
    with the QR code and slip through. Not applicable without parsed text."""
    ex, text = ctx.extracted, ctx.document_text
    if ex is None or ex.gross_total is None or not (text and text.strip()):
        return
    printed = amount_is_printed(ex.gross_total, text)
    yield _check(
        "extract.gross_total_in_document",
        printed,
        E,
        actual=ex.gross_total,
        field="gross_total",
        message=None if printed else "the reported total does not appear in the document text",
    )


# --------------------------------------------------------------------------- QR vs LLM


def cross_fields(ctx: ValidationContext) -> Iterator[CheckResult]:
    qr, ex = ctx.qr, ctx.extracted
    if qr is None or ex is None:
        return
    tol = ctx.policy.tolerance

    yield _check(
        "cross.issuer_nif", qr.issuer_nif == ex.supplier_nif, E,
        expected=qr.issuer_nif, actual=ex.supplier_nif, field="supplier_nif",
    )  # fmt: skip
    buyer_ok = qr.buyer_nif == ex.buyer_nif or (
        qr.buyer_nif == CONSUMIDOR_FINAL and ex.buyer_nif is None
    )
    yield _check(
        "cross.buyer_nif",
        buyer_ok,
        E,
        expected=qr.buyer_nif,
        actual=ex.buyer_nif,
        field="buyer_nif",
    )
    yield _check(
        "cross.issue_date", qr.doc_date == ex.issue_date, E,
        expected=qr.doc_date, actual=ex.issue_date, field="issue_date",
    )  # fmt: skip
    yield _check(
        "cross.doc_number", _norm_text(qr.doc_id) == _norm_text(ex.doc_number), E,
        expected=qr.doc_id, actual=ex.doc_number, field="doc_number",
    )  # fmt: skip
    yield _check(
        "cross.doc_type", qr.doc_type == ex.doc_type, W,
        expected=qr.doc_type, actual=ex.doc_type, field="doc_type",
    )  # fmt: skip
    if qr.atcud != "0":
        yield _check(
            "cross.atcud", _norm_text(qr.atcud) == _norm_text(ex.atcud), E,
            expected=qr.atcud, actual=ex.atcud, field="atcud",
        )  # fmt: skip
    yield _check(
        "cross.gross_total", _close(qr.gross_total, ex.gross_total, tol), E,
        expected=qr.gross_total, actual=ex.gross_total, field="gross_total",
    )  # fmt: skip
    yield _check(
        "cross.tax_total", _close(qr.total_taxes, ex.tax_total, tol), E,
        expected=qr.total_taxes, actual=ex.tax_total, field="tax_total",
    )  # fmt: skip
    if ex.net_total is not None:
        yield _check(
            "cross.net_total", _close(qr.net_total, ex.net_total, tol), E,
            expected=qr.net_total, actual=ex.net_total, field="net_total",
        )  # fmt: skip


def _qr_bases_by_rate(
    ctx: ValidationContext, qr: FiscalQR
) -> dict[Decimal, tuple[Decimal, Decimal]]:
    """QR VAT breakdown keyed by rate percentage: rate -> (base, vat). 0% = exempt."""
    by_rate: dict[Decimal, tuple[Decimal, Decimal]] = {}
    for block in qr.vat_blocks:
        if block.region == "0":
            continue
        rates = ctx.vat.rates(block.region, qr.doc_date).by_type()
        if block.exempt_base is not None:
            base, vat = by_rate.get(Decimal(0), (Decimal(0), Decimal(0)))
            by_rate[Decimal(0)] = (base + block.exempt_base, vat)
        for rate_type, base_amount, vat_amount in block.rate_pairs():
            key = rates[rate_type]
            base, vat = by_rate.get(key, (Decimal(0), Decimal(0)))
            by_rate[key] = (base + base_amount, vat + vat_amount)
    return by_rate


def cross_vat_breakdown(ctx: ValidationContext) -> Iterator[CheckResult]:
    qr, ex = ctx.qr, ctx.extracted
    if qr is None or ex is None:
        return
    try:
        qr_rates = _qr_bases_by_rate(ctx, qr)
    except LookupError:
        return  # reported by qr_vat_rates
    tol = ctx.policy.sum_tolerance(ctx.line_count)

    summary = {v.vat_rate: (v.taxable_base, v.vat_amount) for v in ex.vat_summary}
    if summary:
        mismatched = sorted(
            rate
            for rate in set(qr_rates) | set(summary)
            if not (
                rate in qr_rates
                and rate in summary
                and _close(qr_rates[rate][0], summary[rate][0], tol)
                and _close(qr_rates[rate][1], summary[rate][1], tol)
            )
        )
        yield _check(
            "cross.vat_summary",
            not mismatched,
            E,
            expected=_fmt_rates(qr_rates),
            actual=_fmt_rates(summary),
            field="vat_summary",
            message=f"rates differing: {', '.join(f'{r}%' for r in mismatched)}"
            if mismatched
            else None,
        )

    if ex.lines and all(ln.line_total is not None and ln.vat_rate is not None for ln in ex.lines):
        lines_by_rate: dict[Decimal, Decimal] = defaultdict(Decimal)
        for ln in ex.lines:
            assert ln.vat_rate is not None
            assert ln.line_total is not None
            lines_by_rate[ln.vat_rate] += ln.line_total
        qr_bases = {rate: base for rate, (base, _vat) in qr_rates.items()}
        ok = set(lines_by_rate) == set(qr_bases) and all(
            _close(lines_by_rate[r], qr_bases[r], tol) for r in qr_bases
        )
        yield _check(
            "cross.lines_by_rate",
            ok,
            E,
            expected=_fmt_rates({r: (b, None) for r, b in qr_bases.items()}),
            actual=_fmt_rates({r: (b, None) for r, b in lines_by_rate.items()}),
            field="lines",
            message=None if ok else "line totals grouped by VAT rate do not match the QR bases",
        )


def _fmt_rates(rates: Mapping[Decimal, tuple[Decimal, Decimal | None]]) -> str:
    parts = []
    for rate in sorted(rates):
        base, vat = rates[rate]
        parts.append(f"{rate.normalize()}%: {base}" + (f" / {vat}" if vat is not None else ""))
    return "; ".join(parts)


# --------------------------------------------------------------------------- arithmetic


def arith_lines(ctx: ValidationContext) -> Iterator[CheckResult]:
    ex = ctx.extracted
    if ex is None:
        return
    for index, ln in enumerate(ex.lines):
        if ln.quantity is None or ln.unit_price is None or ln.line_total is None:
            continue
        expected = (ln.quantity * ln.unit_price - (ln.discount or 0)).quantize(Decimal("0.01"))
        yield _check(
            f"arith.line_amount[{index}]",
            _close(expected, ln.line_total, ctx.policy.sum_tolerance(1)),
            E,
            expected=expected,
            actual=ln.line_total,
            field=f"lines[{index}].line_total",
            message=f"{ln.quantity} x {ln.unit_price} - {ln.discount or 0} ≠ {ln.line_total}",
        )


def arith_totals(ctx: ValidationContext) -> Iterator[CheckResult]:
    ex = ctx.extracted
    if ex is None:
        return
    n = ctx.line_count
    if ex.lines and ex.net_total is not None and all(ln.line_total is not None for ln in ex.lines):
        total = sum((ln.line_total or Decimal(0) for ln in ex.lines), Decimal(0))
        yield _check(
            "arith.lines_sum_net", _close(total, ex.net_total, ctx.policy.sum_tolerance(n)), E,
            expected=total, actual=ex.net_total, field="net_total",
            message="sum of line totals differs from the net total",
        )  # fmt: skip
    if ex.net_total is not None and ex.tax_total is not None and ex.gross_total is not None:
        expected = ex.net_total + ex.tax_total
        yield _check(
            "arith.net_plus_tax", _close(expected, ex.gross_total, ctx.policy.tolerance), E,
            expected=expected, actual=ex.gross_total, field="gross_total",
            message="net total + VAT differs from the gross total",
        )  # fmt: skip
    if ex.vat_summary and ex.tax_total is not None:
        vat_sum = sum((v.vat_amount for v in ex.vat_summary), Decimal(0))
        yield _check(
            "arith.vat_summary_sum",
            _close(vat_sum, ex.tax_total, ctx.policy.sum_tolerance(len(ex.vat_summary))),
            E, expected=vat_sum, actual=ex.tax_total, field="tax_total",
            message="VAT summary does not add up to the total VAT",
        )  # fmt: skip


def vat_line_rates(ctx: ValidationContext) -> Iterator[CheckResult]:
    ex = ctx.extracted
    doc_date = _doc_date(ctx)
    if ex is None or doc_date is None or not ex.lines:
        return
    region = _region(ctx)
    try:
        allowed = ctx.vat.allowed_rates(region, doc_date)
    except LookupError:
        return
    bad = sorted({ln.vat_rate for ln in ex.lines if ln.vat_rate is not None} - allowed)
    yield _check(
        "vat.line_rates_allowed",
        not bad,
        E,
        expected=", ".join(f"{r.normalize()}%" for r in sorted(allowed)),
        actual=", ".join(f"{r.normalize()}%" for r in bad) or None,
        field="lines",
        message=f"rate(s) not valid in {region}" if bad else None,
    )


# --------------------------------------------------------------------------- duplicates & anomalies


def duplicates(ctx: ValidationContext) -> Iterator[CheckResult]:
    exact = [m for m in ctx.duplicates if m.exact]
    fuzzy = [m for m in ctx.duplicates if not m.exact]
    yield _check(
        "duplicate.exact",
        not exact,
        E,
        actual=", ".join(f"#{m.invoice_id}" for m in exact) or None,
        message="; ".join(m.reason for m in exact) or None,
    )
    yield _check(
        "duplicate.fuzzy",
        not fuzzy,
        W,
        actual=", ".join(f"#{m.invoice_id}" for m in fuzzy) or None,
        message="; ".join(m.reason for m in fuzzy) or None,
    )


def anomalies(ctx: ValidationContext) -> Iterator[CheckResult]:
    history = ctx.supplier_history
    if history is None:
        return
    yield _check(
        "anomaly.unknown_supplier",
        history.known,
        W,
        message=None if history.known else "first invoice from this supplier",
    )
    amount = (
        ctx.qr.gross_total if ctx.qr else (ctx.extracted.gross_total if ctx.extracted else None)
    )
    policy = ctx.policy.anomalies
    if amount is None or len(history.gross_totals) < policy.min_history:
        return
    result = amount_outlier(
        amount,
        history.gross_totals,
        z_threshold=policy.z_threshold,
        min_log_spread=policy.min_log_spread,
    )
    yield _check(
        "anomaly.amount_outlier",
        not result.is_outlier,
        W,
        expected=f"{result.lower} – {result.upper}",
        actual=amount,
        field="gross_total",
        message=f"far from this supplier's usual amount (median {result.median}, "
        f"z={result.z_score})"
        if result.is_outlier
        else None,
    )


DEFAULT_RULES: tuple[Rule, ...] = (
    qr_present,
    qr_status,
    qr_nifs,
    qr_totals,
    qr_vat_rates,
    date_not_future,
    extract_required,
    extract_grounded,
    cross_fields,
    cross_vat_breakdown,
    arith_lines,
    arith_totals,
    vat_line_rates,
    duplicates,
    anomalies,
)
