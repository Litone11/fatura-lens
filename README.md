# FaturaLens

> Intelligent processing of Portuguese invoices — LLM extraction **cross-validated against the ATCUD QR code**.

![status](https://img.shields.io/badge/status-beta-yellow) ![python](https://img.shields.io/badge/python-3.12-blue) ![license](https://img.shields.io/badge/license-MIT-green)

---

## The problem

Portuguese SMEs and accounting firms still spend hours typing invoice data into their ERP by hand. Generic OCR/LLM tools extract data, but nobody can trust it without manual checking — so the time saving disappears.

## The idea

Every certified Portuguese invoice carries a **fiscal QR code** (Portaria n.º 195/2020) containing the issuer and buyer NIF, document type, date, ATCUD, VAT breakdown and totals.

FaturaLens uses that QR code as **ground truth**:

1. The QR code is decoded deterministically (no AI, no errors).
2. An LLM extracts everything from the printed document — including the fields the QR code also carries, without ever seeing the QR values — plus what the QR does *not* contain: supplier name, address, line items, payment terms.
3. Both sources are **cross-validated** together with arithmetic checks.
4. Invoices that pass every check are **auto-approved**; the rest go to a human review queue with the exact discrepancy highlighted.

The result: automation you can actually trust, with a measurable auto-approval rate.

---

## Features

- **ATCUD QR parsing** — decodes all fiscal fields (`A:` issuer NIF, `B:` buyer NIF, `F:` date, `H:` ATCUD, `I*/J*/K*` VAT breakdown per fiscal space, `N:` total tax, `O:` gross total, …) with strict syntax/order checks; zbar + OpenCV decoding with pre-processing for scans
- **NIF validation** — mod-11 check digit, plus entity-type prefix check
- **Document parsing** — Docling (layout, tables, OCR) with an optional PaddleOCR fallback; text boxes kept for highlighting
- **LLM structured extraction** — Pydantic schema via structured outputs, page images + layout text, retries on invalid output, token/cost tracking; provider-agnostic interface (Claude implementation + offline fake provider)
- **Cross-validation engine** (≈ 30 rules, configurable severities and tolerances)
  - QR values vs LLM-extracted values (NIFs, date, number, ATCUD, totals, VAT breakdown)
  - Σ line items = net total; net + VAT = gross total; qty × price − discount = line total
  - QR internal arithmetic; VAT rates consistent with the fiscal region (mainland / Açores / Madeira, with effective dates)
- **Duplicate detection** — exact (file hash, issuer + ATCUD, issuer + number) and fuzzy (supplier + amount + date window) for documents without a QR code
- **Anomaly flags** — invalid NIF, future date, amount far outside supplier history (robust z-score on log amounts), unknown supplier
- **Human review queue** — side-by-side page view with highlighted discrepancies, QR-vs-LLM table, corrections, approve/reject
- **Export** — CSV, JSON and an HMAC-signed webhook (with retries and delivery log) for ERP integration

---

## Architecture

```mermaid
flowchart LR
    U[Upload PDF / image] --> API[FastAPI]
    API --> Q[(Redis / RQ)]
    Q --> W[Worker]
    W --> QR[QR decoder<br/>zbar + OpenCV]
    W --> OCR[Document parsing<br/>Docling / PaddleOCR]
    OCR --> LLM[LLM structured extraction]
    QR --> V[Validation engine]
    LLM --> V
    V -->|all checks pass| A[Auto-approved]
    V -->|discrepancy| R[Review queue]
    A --> DB[(PostgreSQL)]
    R --> DB
    DB --> UI[Streamlit review UI]
    DB --> EX[Export: CSV / JSON / webhook]
```

---

## Tech stack

| Layer | Technology |
|---|---|
| API | FastAPI, Pydantic v2 |
| Workers | RQ + Redis |
| Document parsing | Docling (primary, with RapidOCR), PaddleOCR (optional fallback for scans) |
| QR decoding | pyzbar (zbar), OpenCV, pypdfium2 |
| Extraction | Claude via the Anthropic SDK structured outputs (provider-agnostic interface) |
| Database | PostgreSQL 17, SQLAlchemy 2, Alembic |
| Frontend | Streamlit (MVP) → React (later) |
| Infra | Docker Compose, Caddy, GitHub Actions |
| Testing | pytest, hypothesis (property-based tests for validators) |
| Tooling | uv, ruff, mypy (strict) |

---

## Data model (core)

```
suppliers          (id, nif, name, address, first_seen_at)
invoices           (id, supplier_id, buyer_nif, atcud, doc_type, doc_number, issue_date, due_date,
                    net_total, tax_total, gross_total, status, source_file, file_sha256,
                    qr_payload, extraction, corrections, llm_*, processing_ms, created_at, …)
invoice_lines      (id, invoice_id, position, description, quantity, unit_price, discount, vat_rate, line_total)
vat_breakdown      (id, invoice_id, fiscal_region, rate_type, taxable_base, vat_amount, source)
validation_results (id, invoice_id, check_name, passed, expected, actual, severity, field, message)
review_tasks       (id, invoice_id, reason, assigned_to, resolved_at, resolution, notes)
webhook_deliveries (id, invoice_id, event, url, delivery_id, attempt, success, status_code, error)
```

Invoice status: `pending → processing → auto_approved | needs_review | duplicate | failed`, and after review `approved | rejected`.

---

## Repository structure

```
fatura-lens/
├── api/                  # FastAPI app (routes, schemas, dependencies)
├── worker/               # pipeline, RQ jobs, webhooks
├── core/
│   ├── qr/               # ATCUD QR decoding, parsing, building
│   ├── nif.py            # NIF validation
│   ├── vat.py            # VAT rates per fiscal region
│   ├── extraction/       # parsing (Docling) + LLM extraction + normalisation
│   ├── validation/       # cross-validation rules and engine
│   ├── duplicates.py
│   └── anomalies.py
├── db/
│   └── migrations/       # Alembic
├── ui/                   # Streamlit app
├── eval/
│   ├── generator/        # synthetic invoice generator (with ground truth)
│   └── run_eval.py       # computes metrics
├── config/               # VAT rates, validation policy, LLM pricing
├── data/
│   ├── synthetic/        # generated, git-ignored
│   └── real/             # git-ignored — never commit real invoices
├── deploy/ docs/ scripts/
├── tests/
├── docker-compose.yml
└── README.md
```

---

## Getting started

```bash
git clone https://github.com/Litone11/fatura-lens.git
cd fatura-lens
cp .env.example .env          # add your LLM API key
docker compose up --build
```

- API docs: http://localhost:8000/docs
- UI: http://localhost:8501

**Offline demo (no API key):** generate synthetic invoices and run with the fake provider, which returns the generator's ground truth for each document:

```bash
docker compose exec api python -m eval.generator --n 50
LLM_PROVIDER=fake docker compose up -d
curl -F files=@data/synthetic/inv_00001.pdf http://localhost:8000/invoices
```

Run tests and evaluation:

```bash
docker compose exec api pytest
docker compose exec api python -m eval.generator --n 500
docker compose exec api python -m eval.run_eval
```

### Local development

```bash
brew install uv zbar            # Debian/Ubuntu: apt install libzbar0
uv sync --group parsing --group ui
docker compose up -d db redis
uv run alembic upgrade head
uv run uvicorn api.main:app --reload
uv run python -m worker.main
uv run streamlit run ui/app.py
make lint typecheck test-all    # ruff, mypy --strict, pytest
```

### API overview

| Method | Path | |
|---|---|---|
| `POST` | `/invoices` | upload one or more PDFs/images (multipart `files`) |
| `GET` | `/invoices` | list, filter by `status`, `supplier_nif`, `q`, dates |
| `GET` | `/invoices/{id}` | detail: QR, extraction, lines, VAT, validation results |
| `GET` | `/invoices/{id}/file` · `/pages/{n}` · `/boxes` | original file, rendered page, text boxes |
| `POST` | `/invoices/{id}/review` | `approve` (with optional corrections) or `reject` |
| `POST` | `/invoices/{id}/reprocess` | re-run the pipeline |
| `GET` | `/review/queue` · `/stats` | review queue, dashboard numbers |
| `GET` | `/export.csv` · `/export.json` | approved invoices for the ERP |

Set `API_KEY` to require an `X-API-Key` header. Deployment: see [docs/deploy.md](docs/deploy.md).

---

## Evaluation

**Dataset**
- **Synthetic:** 500+ invoices generated with `Faker(pt_PT)` + `reportlab` + valid fiscal QR codes, 4 layouts (classic, modern, till receipt, minimal), varying fonts, rotation, noise, blur and JPEG artefacts (~30% "scans") — with full ground truth and ~15% **injected errors** (invalid NIF, future date, wrong VAT rate, printed total ≠ QR, line sum mismatch, buyer mismatch, missing QR, duplicates).
- **Real:** personal invoices, anonymised (git-ignored).

**Metrics** (to be filled in as the project progresses)

| Metric | Target | Result |
|---|---|---|
| Field-level accuracy (header fields) | ≥ 98% | — |
| Line-item accuracy | ≥ 90% | — |
| Auto-approval rate | ≥ 80% | — |
| False auto-approvals (wrong data approved) | < 0.5% | — |
| Throughput | — | — invoices/min |
| Cost per invoice | — | — € |
| p95 latency | — | — s |

Fill this table with a real-LLM run: `python -m eval.run_eval --provider anthropic --limit 100 --update-readme` (a `--max-cost` budget stops the run early).

**Offline benchmark of the deterministic layer** (500 synthetic invoices, fake provider that returns the ground truth with a given rate of simulated reading mistakes — wrong total, NIF digit, line amount, swapped date):

| Simulated LLM misreads | Header accuracy | Auto-approval (clean invoices) | False auto-approvals | Error recall | Duplicate recall |
|---|---|---|---|---|---|
| 0% | 100.0% | 100.0% | **0 / 500** | 100% | 100% |
| 5% | 99.6% | 94.7% | **0 / 500** | 100% | 100% |
| 20% | 98.6% | 80.0% | **0 / 500** | 100% | 100% |

Every misread that changes a value the QR code or the arithmetic can check is caught: the cost of a bad extraction is a lower auto-approval rate, never wrong data in the ERP. The QR code was decoded from 100% of the documents that carry one, scans included. CI runs this benchmark on every push and fails on any false auto-approval.

---

## Roadmap

- [x] **Foundations**
  - [x] Repo, Docker Compose, CI
  - [x] ATCUD QR decoder + field parser (with unit tests)
  - [x] NIF validator (property-based tests)
  - [x] Database schema + migrations
- [x] **Extraction & validation**
  - [x] Document parsing pipeline
  - [x] LLM structured extraction with retries
  - [x] Cross-validation rules engine
- [x] **Backend**
  - [x] Upload API + async workers
  - [x] Persistence, duplicate detection, anomaly flags
- [x] **Evaluation**
  - [x] Synthetic invoice generator
  - [x] Evaluation script + metrics table above (offline); real-LLM run pending
- [ ] **Product**
  - [x] Review UI with highlighted discrepancies
  - [x] CSV / JSON / webhook export
  - [ ] Cloud deployment + demo video (deployment files ready: [docs/deploy.md](docs/deploy.md))

**Later:** SAF-T (PT) export, e-mail inbox ingestion, multi-tenant accounts, second LLM provider for cost/accuracy comparison.

---

## Design decisions

- **Deterministic first, AI second.** Anything that can be read deterministically (QR code, arithmetic) is never delegated to the LLM.
- **Independent sources.** The LLM never sees the QR values — otherwise it could copy them and the cross-check would be meaningless. It is told to report what is printed, even when inconsistent.
- **Provider-agnostic LLM layer.** Swap models without touching the pipeline; compare cost vs accuracy.
- **Fail closed.** An invoice is only auto-approved when *every* blocking check passes. No QR code means no ground truth, so it goes to review.
- **Configurable policy.** Tolerances, severities and anomaly thresholds live in `config/validation.yaml`; VAT rates (with effective dates) in `config/vat_rates.yaml`.
- **Robust anomaly detection.** Invoice amounts are heavy-tailed, so outliers are measured with a modified z-score on log amounts and only after 10 approved invoices from the supplier.

## Privacy

Real invoices contain personal and commercial data. They are stored only in `data/real/` (git-ignored, also blocked by a pre-commit hook) and should be anonymised before any use in evaluation.

## License

MIT
