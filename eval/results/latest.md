| Metric | Target | Result |
|---|---|---|
| Field-level accuracy (header fields) | ≥ 98% | 100.0% |
| Line-item accuracy | ≥ 90% | 100.0% |
| Auto-approval rate | ≥ 80% | 100.0% of clean invoices (85.0% of all) |
| False auto-approvals (wrong data approved) | < 0.5% | 0.00% (0 of 100) |
| Throughput | — | 2034.0 invoices/min |
| Cost per invoice | — | $0.0000 |
| p95 latency | — | 0.5 s |

_100 synthetic invoices, provider=fake, model=fake, parser=none, 2026-11-27_

```json
{
  "documents": 100,
  "header_accuracy": 1.0,
  "line_accuracy": 1.0,
  "auto_approval_rate": 0.85,
  "auto_approval_rate_clean": 1.0,
  "false_auto_approvals": 0,
  "false_auto_approval_rate": 0.0,
  "status_accuracy": 1.0,
  "error_recall": 1.0,
  "duplicate_recall": 1.0,
  "qr_decode_rate": 1.0,
  "extraction_failures": 0,
  "throughput_per_min": 2034.0041698308212,
  "cost_per_invoice_usd": 0.0,
  "total_cost_usd": 0.0,
  "latency_p50_s": 0.041,
  "latency_p95_s": 0.487,
  "wall_time_s": 2.9498464599996623,
  "blocking_checks": {
    "cross.buyer_nif": 4,
    "qr.issuer_nif_valid": 3,
    "duplicate.exact": 3,
    "cross.gross_total": 3,
    "arith.net_plus_tax": 3,
    "qr.present": 2,
    "vat.line_rates_allowed": 1
  },
  "by_variant": {
    "digital": {
      "documents": 68,
      "header_accuracy": 1.0,
      "auto_approval_rate": 0.8235294117647058
    },
    "scan": {
      "documents": 32,
      "header_accuracy": 1.0,
      "auto_approval_rate": 0.90625
    }
  }
}
```
