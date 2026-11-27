# FaturaLens

> Intelligent processing of Portuguese invoices — LLM extraction **cross-validated against the ATCUD QR code**.

![status](https://img.shields.io/badge/status-in%20development-orange) ![python](https://img.shields.io/badge/python-3.12-blue) ![license](https://img.shields.io/badge/license-MIT-green)

---

## The problem

Portuguese SMEs and accounting firms still spend hours typing invoice data into their ERP by hand. Generic OCR/LLM tools extract data, but nobody can trust it without manual checking — so the time saving disappears.

## The idea

Every certified Portuguese invoice carries a **fiscal QR code** (Portaria n.º 195/2020) containing the issuer and buyer NIF, document type, date, ATCUD, VAT breakdown and totals.

FaturaLens uses that QR code as **ground truth**:

1. The QR code is decoded deterministically (no AI, no errors).
2. An LLM extracts everything the QR code does *not* contain — supplier name, address, line items, payment terms.
3. Both sources are **cross-validated** together with arithmetic checks.
4. Invoices that pass every check are **auto-approved**; the rest go to a human review queue with the exact discrepancy highlighted.

The result: automation you can actually trust, with a measurable auto-approval rate.

---

## Features

- **ATCUD QR parsing** — decodes all fiscal fields (`A:` issuer NIF, `B:` buyer NIF, `F:` date, `H:` ATCUD, `I*` VAT breakdown, `N:` total tax, `O:` gross total, …)
- **NIF validation** — mod-11 check digit, plus entity-type prefix check
- **LLM structured extraction** — Pydantic schemas, retries on invalid output
- **Cross-validation engine**
  - QR values vs LLM-extracted values
  - Σ line items = net total; net + VAT = gross total
  - VAT rates consistent with the fiscal region (mainland / Açores / Madeira — rates configurable)
- **Duplicate detection** — exact (ATCUD) and fuzzy (supplier + amount + date window) for documents without a QR code
- **Anomaly flags** — invalid NIF, future date, amount far outside supplier history, unknown supplier
- **Human review queue** — side-by-side PDF view with highlighted discrepancies
- **Export** — CSV, JSON and a webhook for ERP integration

---

## Architecture

```mermaid
flowchart LR
    U[Upload PDF / image] --> API[FastAPI]
    API --> Q[(Job queue)]
    Q --> W[Worker]
    W --> QR[QR decoder<br/>OpenCV + pyzbar]
    W --> OCR[Document parsing<br/>Docling / PaddleOCR]
    OCR --> LLM[LLM structured extraction]
    QR --> V[Validation engine]
    LLM --> V
    V -->|all checks pass| A[Auto-approved]
    V -->|discrepancy| R[Review queue]
    A --> DB[(PostgreSQL)]
    R --> DB
    DB --> UI[Web UI]
    DB --> EX[Export: CSV / JSON / webhook]
```

---

## Tech stack

| Layer | Technology |
|---|---|
| API | FastAPI, Pydantic v2 |
| Workers | Celery or RQ + Redis |
| Document parsing | Docling (primary), PaddleOCR (fallback for scans) |
| QR decoding | OpenCV, pyzbar |
| Extraction | LLM with structured output (provider-agnostic interface) |
| Database | PostgreSQL 17 |
| Frontend | Streamlit (MVP) → React (later) |
| Infra | Docker Compose, GitHub Actions, deployed on a cloud VM |
| Testing | pytest, hypothesis (property-based tests for validators) |

---

## Data model (core)

```
suppliers          (id, nif, name, address, first_seen_at)
invoices           (id, supplier_id, buyer_nif, atcud, doc_type, issue_date,
                    net_total, tax_total, gross_total, status, source_file, created_at)
invoice_lines      (id, invoice_id, description, quantity, unit_price, vat_rate, line_total)
vat_breakdown      (id, invoice_id, fiscal_region, rate_type, taxable_base, vat_amount)
validation_results (id, invoice_id, check_name, passed, expected, actual, severity)
review_tasks       (id, invoice_id, reason, assigned_to, resolved_at, resolution)
```

---

## Repository structure

```
fatura-lens/
├── api/                  # FastAPI app (routes, schemas, dependencies)
├── worker/               # async processing jobs
├── core/
│   ├── qr/               # ATCUD QR decoding + field parsing
│   ├── nif.py            # NIF validation
│   ├── extraction/       # parsing + LLM extraction
│   ├── validation/       # cross-validation rules
│   └── duplicates.py
├── db/
│   └── migrations/       # Alembic
├── ui/                   # Streamlit app
├── eval/
│   ├── generator/        # synthetic invoice generator (with ground truth)
│   └── run_eval.py       # computes metrics
├── data/
│   ├── synthetic/
│   └── real/             # git-ignored — never commit real invoices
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

Run tests and evaluation:

```bash
docker compose exec api pytest
docker compose exec api python -m eval.generator --n 500
docker compose exec api python -m eval.run_eval
```

---

## Evaluation

**Dataset**
- **Synthetic:** 500+ invoices generated with `Faker(pt_PT)` + `reportlab` + valid fiscal QR codes, varying layouts, fonts, rotation and noise — with full ground truth.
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

---

## Roadmap

- [ ] **Week 1 — Foundations**
  - [ ] Repo, Docker Compose, CI
  - [ ] ATCUD QR decoder + field parser (with unit tests)
  - [ ] NIF validator (property-based tests)
  - [ ] Database schema + migrations
- [ ] **Week 2 — Extraction & validation**
  - [ ] Document parsing pipeline
  - [ ] LLM structured extraction with retries
  - [ ] Cross-validation rules engine
- [ ] **Week 3 — Backend**
  - [ ] Upload API + async workers
  - [ ] Persistence, duplicate detection, anomaly flags
- [ ] **Week 4 — Evaluation**
  - [ ] Synthetic invoice generator
  - [ ] Evaluation script + metrics table above
- [ ] **Week 5 — Product**
  - [ ] Review UI with highlighted discrepancies
  - [ ] CSV / JSON / webhook export
  - [ ] Cloud deployment + demo video

**Later:** SAF-T (PT) export, e-mail inbox ingestion, multi-tenant accounts.

---

## Design decisions

- **Deterministic first, AI second.** Anything that can be read deterministically (QR code, arithmetic) is never delegated to the LLM.
- **Provider-agnostic LLM layer.** Swap models without touching the pipeline; compare cost vs accuracy.
- **Fail closed.** An invoice is only auto-approved when *every* check passes.

## Privacy

Real invoices contain personal and commercial data. They are stored only in `data/real/` (git-ignored) and should be anonymised before any use in evaluation.

## License

MIT
