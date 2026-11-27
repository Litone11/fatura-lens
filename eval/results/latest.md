| Metric | Target | Result |
|---|---|---|
| Field-level accuracy (header fields) | ≥ 98% | 99.6% |
| Line-item accuracy | ≥ 90% | 100.0% |
| Auto-approval rate | ≥ 80% | 93.5% of clean invoices (80.4% of all) |
| False auto-approvals (wrong data approved) | < 0.5% | 0.00% (0 of 500) |
| Throughput | — | 2265.8 invoices/min |
| Cost per invoice | — | $0.0000 |
| p95 latency | — | 0.6 s |

_500 synthetic invoices, provider=fake, model=fake, parser=none, 2026-11-27_

```json
{
  "documents": 500,
  "header_accuracy": 0.9958181818181818,
  "line_accuracy": 0.99981,
  "auto_approval_rate": 0.804,
  "auto_approval_rate_clean": 0.9348837209302325,
  "false_auto_approvals": 0,
  "false_auto_approval_rate": 0.0,
  "status_accuracy": 0.944,
  "error_recall": 1.0,
  "duplicate_recall": 1.0,
  "qr_decode_rate": 1.0,
  "extraction_failures": 0,
  "throughput_per_min": 2265.821723226021,
  "cost_per_invoice_usd": 0.0,
  "total_cost_usd": 0.0,
  "latency_p50_s": 0.036,
  "latency_p95_s": 0.573,
  "wall_time_s": 13.240229667004314,
  "blocking_checks": {
    "arith.net_plus_tax": 20,
    "vat.line_rates_allowed": 15,
    "cross.gross_total": 14,
    "qr.present": 14,
    "cross.lines_by_rate": 14,
    "cross.buyer_nif": 13,
    "duplicate.exact": 11,
    "qr.issuer_nif_valid": 8,
    "anomaly.amount_outlier": 8,
    "arith.lines_sum_net": 7,
    "cross.vat_summary": 7,
    "cross.issuer_nif": 6,
    "cross.tax_total": 6,
    "arith.vat_summary_sum": 6,
    "date.not_future": 6
  },
  "by_variant": {
    "digital": {
      "documents": 362,
      "header_accuracy": 0.9957307885484681,
      "auto_approval_rate": 0.7983425414364641
    },
    "scan": {
      "documents": 138,
      "header_accuracy": 0.9960474308300397,
      "auto_approval_rate": 0.8188405797101449
    }
  }
}
```
