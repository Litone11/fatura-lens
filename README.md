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
- **LLM structured extraction** — Pydantic schema via structured outputs, page images + layout text, retries on invalid output, token/cost tracking; provider-agnostic interface: Claude, a **local model** (Ollama or MLX, including a fine-tuned Qwen3-1.7B that runs free on a laptop) and an offline fake provider
- **Cross-validation engine** (≈ 30 rules, configurable severities and tolerances)
  - QR values vs LLM-extracted values (NIFs, date, number, ATCUD, totals, VAT breakdown)
  - Σ line items = net total; net + VAT = gross total; qty × price − discount = line total
  - QR internal arithmetic; VAT rates consistent with the fiscal region (mainland / Açores / Madeira, with effective dates)
  - Grounding: the reported total must be printed in the document text (a model that computes net + VAT instead of reading a wrong printed total is caught)
- **Duplicate detection** — exact (file hash, issuer + ATCUD, issuer + number) and fuzzy (supplier + amount + date window) for documents without a QR code
- **Anomaly flags** — invalid NIF, future date, amount far outside supplier history (robust z-score on log amounts), unknown supplier
- **Review website** (Portuguese, server-rendered, no build step) — sign-in with accounts; dashboard; invoice list with filters and export; the invoice page shows the document with every value that matches the QR code ticked and every mismatch outlined, each failed check explained in plain Portuguese, corrections with one-click "use the QR value", and a history of who approved or rejected what; a review queue that moves straight to the next invoice; drag-and-drop upload with live progress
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
    DB --> UI[Review website<br/>FastAPI + Jinja2]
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
| Extraction | Claude via the Anthropic SDK structured outputs, or a local model via Ollama / `mlx_lm.server` (provider-agnostic interface) |
| Fine-tuning | mlx-lm LoRA on Qwen3-1.7B (4-bit), trained on synthetic invoices and on the system's own approved invoices |
| Database | PostgreSQL 17, SQLAlchemy 2, Alembic |
| Website | Server-rendered pages on the same FastAPI app (Jinja2, a little plain JavaScript, no build step), session sign-in |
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
├── web/                  # review website: pages, templates, static files, accounts
├── eval/
│   ├── generator/        # synthetic invoice generator (with ground truth)
│   ├── run_eval.py       # computes metrics
│   ├── parse_cache.py    # parallel pre-parse (OCR once, reuse everywhere)
│   └── finetune.py       # builds the chat JSONL for LoRA fine-tuning
├── train/                # LoRA training config
├── config/               # VAT rates, validation policy, LLM pricing
├── data/
│   ├── synthetic/        # generated, git-ignored
│   └── real/             # git-ignored — never commit real invoices
├── models/               # LoRA adapters, git-ignored (published as release assets)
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

- Website: http://localhost:8000 (the first visit asks you to create the first account)
- API docs: http://localhost:8000/docs

More accounts: `make user EMAIL=ana@empresa.pt NAME="Ana Silva"`. If another Postgres already uses port 5432, set `DB_PORT=5433` in `.env`.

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
uv sync --group parsing
docker compose up -d db redis
uv run alembic upgrade head
uv run uvicorn api.main:app --reload   # website and API on http://localhost:8000
uv run python -m worker.main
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
- **Held-out layout:** 150 invoices in a fifth layout (`boxed`) that no model was trained on, to measure generalisation.
- **Real:** personal invoices, anonymised (git-ignored).

**Metrics**

| Metric | Target | Result |
|---|---|---|
| Field-level accuracy (header fields) | ≥ 98% | 98.8% |
| Line-item accuracy | ≥ 90% | 98.8% |
| Auto-approval rate | ≥ 80% | 89.1% of clean invoices (76.6% of all) |
| False auto-approvals (wrong data approved) | < 0.5% | 0.00% (0 of 500) |
| Throughput | — | 9.3 invoices/min |
| Cost per invoice | — | $0.0000 |
| p95 latency | — | 15.4 s |

_Last evaluation: 500 synthetic invoices, fine-tuned Qwen3-1.7B LoRA on a 16 GB Apple M5 (provider=local), parser=docling, 2026-11-27_

The table shows the fine-tuned local model (details below). The same evaluation with Claude: `python -m eval.run_eval --provider anthropic --limit 100 --update-readme` (a `--max-cost` budget stops the run early).

**Offline benchmark of the deterministic layer** (500 synthetic invoices, fake provider that returns the ground truth with a given rate of simulated reading mistakes — wrong total, NIF digit, line amount, swapped date):

| Simulated LLM misreads | Header accuracy | Auto-approval (clean invoices) | False auto-approvals | Error recall | Duplicate recall |
|---|---|---|---|---|---|
| 0% | 100.0% | 100.0% | **0 / 500** | 100% | 100% |
| 5% | 99.6% | 94.7% | **0 / 500** | 100% | 100% |
| 20% | 98.6% | 80.0% | **0 / 500** | 100% | 100% |

Every misread that changes a value the QR code or the arithmetic can check is caught: the cost of a bad extraction is a lower auto-approval rate, never wrong data in the ERP. The QR code was decoded from 100% of the documents that carry one, scans included. CI runs this benchmark on every push and fails on any false auto-approval.

### Local model: fine-tuned Qwen3-1.7B (free, private)

Extraction can run on a laptop, with no API cost and no document leaving the machine. `Qwen3-1.7B` (4-bit) was fine-tuned with LoRA ([mlx-lm](https://github.com/ml-explore/mlx-lm), 17 M trainable parameters, ~2 h on a 16 GB Apple M5) on ~1,050 synthetic invoices. These cover the base layouts plus a randomised layout with varied labels, fonts, number/date formats, currencies and distractor text ([`eval/generator/styled.py`](eval/generator/styled.py)). None of the test documents were seen in training: the 500-invoice evaluation set has a different seed, and the last row uses a **layout held out from training** (`boxed`).

| Model | Test set | Header accuracy | Line accuracy | Auto-approval (clean) | False auto-approvals | Error recall | LLM time p50 | Cost |
|---|---|---|---|---|---|---|---|---|
| qwen3:4b-instruct, generic (Ollama, schema-constrained) | 50 synthetic | 92.5% | 93.0% | 53.3% | 0 / 50 | 100% | 17.3 s | $0 |
| **Qwen3-1.7B + FaturaLens LoRA** (MLX) | same 50 | **99.1%** | **99.7%** | **93.3%** | 0 / 50 | 100% | **5.5 s** | $0 |
| **Qwen3-1.7B + FaturaLens LoRA** (MLX) | 500 synthetic | 98.8% | 98.8% | 89.1% | **0 / 500** | 100% | 5.7 s | $0 |
| **Qwen3-1.7B + FaturaLens LoRA** (MLX) | 150, unseen layout | 97.9% | 98.4% | 77.4% | **0 / 150** | 100% | 5.7 s | $0 |

- **Half the size, 3× faster, more accurate.** The generic 4B model is not wrong in ways the validation misses, but it is wrong often enough (buyer NIF digits, line amounts) to send half the clean invoices to review, and it writes 50% more tokens.
- **Scans are the limit, not the model.** 97% of clean digital invoices are auto-approved (96% on the unseen layout), against 69% of scans (52%): OCR misreads digits and the validation, correctly, refuses numbers that do not add up.
- **What the evaluation caught.** In the first run the fine-tuned model twice reported net + VAT instead of a deliberately wrong printed total. Everything then agreed with the QR code, and 2 of 500 wrong invoices were auto-approved. The grounding check now requires the reported total to be printed in the document: it catches both and flags no clean invoice.
- **Known limitation.** The supplier name is not in the QR code, so nothing cross-checks it. 9 of the 500 invoices were auto-approved with a supplier name that differs from the truth: 3 only by a final ".", 3 by an OCR typo or word order, and 3 because the customer's name was read as the supplier's. On the unseen layout it was 2 of 150, both the customer's name. Suppliers are stored by NIF and keep the first name read; checking each new name against it is the next step.

Run it:

```bash
uv sync --group parsing --group train   # mlx-lm needs Apple Silicon
make fetch-adapter                      # trained adapter from the GitHub release (67 MB)
make serve-local                        # OpenAI-compatible server on :8080 (base model ~1 GB on first use)
LLM_PROVIDER=local LLM_MODEL=default_model LLM_INPUT=text LOCAL_LLM_API=openai \
  LOCAL_LLM_MODE=plain LOCAL_LLM_URL=http://localhost:8080 uv run python -m worker.main
make eval-local                         # reproduce the table
```

Without a Mac, any Ollama model works through the same provider (`LOCAL_LLM_API=ollama`, `LOCAL_LLM_MODE=constrained` constrains decoding to the JSON schema).

Train it yourself:

```bash
make finetune-data    # 2,000 train + 150 validation invoices, OCR'd once into a parse cache
make finetune         # LoRA with train/lora_qwen3_1.7b.yaml
uv run python -m eval.finetune --from-db   # also learn from your approved invoices (corrections applied)
```

The system labels its own training data: every auto-approved invoice passed the QR and arithmetic checks, and every reviewed invoice carries the reviewer's corrections, so real documents can be added without anyone typing labels, and they never leave the machine.

**Parsing speed:** Docling runs RapidOCR on ONNX Runtime with the "tiny" models and the fast TableFormer mode: 0.3–0.7 s per digital PDF and ~1.7 s per scan (5.3 s with the defaults) on the same Mac, with the same read rate. `python -m eval.parse_cache` parses a dataset once, in parallel, for evaluation and training.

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
  - [x] Evaluation script + metrics table above
  - [x] Local fine-tuned model (Qwen3-1.7B LoRA): zero cost per invoice; Claude run pending an API key
- [ ] **Product**
  - [x] Review website with accounts, highlighted discrepancies and plain-Portuguese explanations
  - [x] CSV / JSON / webhook export
  - [ ] Cloud deployment + demo video (deployment files ready: [docs/deploy.md](docs/deploy.md))

**Later:** SAF-T (PT) export, e-mail inbox ingestion, multi-tenant accounts, supplier-name check against the name already known for each NIF, fine-tuning on real approved invoices.

Known issues, review-UI improvements and new feature ideas, with where to start in the code: [docs/roadmap.md](docs/roadmap.md).

---

## Design decisions

- **Deterministic first, AI second.** Anything that can be read deterministically (QR code, arithmetic) is never delegated to the LLM.
- **Independent sources.** The LLM never sees the QR values — otherwise it could copy them and the cross-check would be meaningless. It is told to report what is printed, even when inconsistent.
- **Provider-agnostic LLM layer.** Swap models without touching the pipeline; compare cost vs accuracy.
- **Fail closed.** An invoice is only auto-approved when *every* blocking check passes. No QR code means no ground truth, so it goes to review.
- **Read, don't compute.** Cross-checks only prove the extraction is *consistent*. A model that "fixes" a wrong printed total by adding net + VAT is consistent by construction, so every reported total must also appear in the document text.
- **Small local model, trained by the system itself.** Every auto-approved invoice is a training example whose NIFs, dates, amounts and lines were checked against the QR code and the arithmetic, and every reviewed invoice adds the reviewer's corrections. A 1.7B model fine-tuned on that data replaces a large API model at zero marginal cost, with the same validation guarding its mistakes.
- **Configurable policy.** Tolerances, severities and anomaly thresholds live in `config/validation.yaml`; VAT rates (with effective dates) in `config/vat_rates.yaml`.
- **Robust anomaly detection.** Invoice amounts are heavy-tailed, so outliers are measured with a modified z-score on log amounts and only after 10 approved invoices from the supplier.

## Privacy

Real invoices contain personal and commercial data. They are stored only in `data/real/` (git-ignored, also blocked by a pre-commit hook) and should be anonymised before any use in evaluation.

## License

MIT
