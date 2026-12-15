# FaturaLens

**Reads Portuguese supplier invoices with an LLM and approves only the ones whose values match the fiscal QR code.** Everything else goes to a short review queue, with the exact problem shown on the document.

[![CI](https://github.com/Litone11/fatura-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/Litone11/fatura-lens/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![status](https://img.shields.io/badge/status-beta-yellow)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/invoice-review-dark.png">
  <img alt="An invoice in the review queue: values that match the QR code are ticked on the document, the wrong total is outlined in red, and the failed checks are explained next to it" src="docs/images/invoice-review.png">
</picture>

<sub>An invoice whose printed total (94,92 €) does not match the QR code (92,84 €). Every value that agrees with the QR code is ticked on the page, and the mismatch is outlined in red.</sub>

---

## Why

Portuguese SMEs and accounting firms still type supplier invoices into their accounting software by hand. OCR and LLM tools can extract the data, but nobody trusts it without checking every invoice, so the time saving disappears.

Every invoice issued by certified software in Portugal carries a **fiscal QR code** (Portaria n.º 195/2020) with the supplier and customer NIF, date, ATCUD, VAT per rate and totals: the same values the supplier reports to the tax authority. FaturaLens uses that QR code as **ground truth** for what the model reads.

## How it works

1. **The QR code is decoded deterministically:** no AI, no guessing.
2. **A language model reads the printed invoice.** It extracts supplier, customer, number, dates, line items, VAT and totals, *without ever seeing the QR values*, so the two sources stay independent.
3. **About 30 checks compare everything:**
   - QR code against what was read (NIFs, date, number, ATCUD, totals, VAT per rate);
   - arithmetic (lines, VAT, totals);
   - NIF check digits and VAT rates per region;
   - duplicates;
   - future dates;
   - unusual amounts for that supplier.
4. **The result:**
   - If every blocking check passes, the invoice is **approved automatically**.
   - If one fails, the invoice goes to **review**, with the problem explained and highlighted.
   - Approved invoices are exported (CSV, JSON or a signed webhook) to the accounting software.

```mermaid
flowchart LR
    U[Upload PDF / photo] --> Q[(Queue)]
    Q --> W[Worker]
    W --> QR[QR decoder<br/>zbar + OpenCV]
    W --> P[Document parsing<br/>Docling + OCR]
    P --> LLM[LLM extraction<br/>local model or Claude]
    QR --> V{~30 checks}
    LLM --> V
    V -->|all pass| A[Auto-approved]
    V -->|something differs| R[Review queue]
    A --> E[Export: CSV / JSON / webhook]
    R -->|a person approves| E
```

## Results

Measured on 500 synthetic invoices that the model never saw in training. Each has full ground truth, and 15% carry a deliberate error (wrong total, wrong NIF, missing QR code, duplicate…):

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

**What it runs on:** a 1.7B model fine-tuned for Portuguese invoices, on a laptop.
- **Free and private:** costs nothing per invoice, and no document leaves the machine.
- **Better than a generic model twice its size:** 99.1% against 92.5% field accuracy, and 3× faster.

**What has not been measured yet:**
- **Scans are harder:** 69% of clean scans are auto-approved, against 97% of digital PDFs. When OCR misreads a digit, the invoice goes to review instead of being approved.
- **Real invoices:** all numbers so far come from synthetic invoices.

Full method, per-model results and known limitations: [docs/evaluation.md](docs/evaluation.md).

## The review website

A server-rendered website in Portuguese, served by the same FastAPI app. It has no build step and needs no JavaScript framework.

<table>
  <tr>
    <td width="50%"><img alt="Dashboard: invoices received, auto-approval rate, value approved, invoices per day and the reasons invoices go to review" src="docs/images/dashboard.png"></td>
    <td width="50%"><img alt="An auto-approved invoice: every value ticked on the document, and the list of checks that passed" src="docs/images/invoice-approved.png"></td>
  </tr>
  <tr>
    <td><sub><b>Dashboard:</b> what came in, what was approved on its own, what is left to review and why.</sub></td>
    <td><sub><b>Auto-approved invoice:</b> every value ticked on the page, with the checks that passed.</sub></td>
  </tr>
  <tr>
    <td><img alt="Review queue listing each invoice and what does not match" src="docs/images/queue.png"></td>
    <td><img alt="Invoice list with status tabs, search, date filter and export" src="docs/images/invoices.png"></td>
  </tr>
  <tr>
    <td><sub><b>Review queue:</b> after each decision the next invoice opens.</sub></td>
    <td><sub><b>Invoices:</b> status tabs, search, dates, and export of approved invoices to CSV or JSON.</sub></td>
  </tr>
</table>

- **Find a value on the page:** click a field or a problem and the document scrolls to where it is printed.
- **Plain-language checks:** every failed check is explained in Portuguese, with the expected and the found value.
- **Fast corrections:** one click on "Usar o valor do QR code" fills in the QR value; Enter never approves by accident.
- **Accounts and history:** each approval or rejection is recorded with who made it, when, what was corrected and the note.
- **Upload:** drag and drop, with live progress while each invoice is read and checked.
- **Security:** scrypt-hashed passwords, signed session cookies, CSRF tokens, sign-in throttling and a strict Content-Security-Policy.
- **Layout:** works on phones and follows the system's dark mode.

## Quick start

You need [Docker](https://docs.docker.com/get-docker/). On a Mac, the free local model also needs [uv](https://docs.astral.sh/uv/) and `brew install zbar`.

### 1. Offline demo (no model, any OS)

The `fake` provider returns the generator's ground truth instead of calling a model. You see the whole pipeline, the checks and the review flow in a few minutes.

```bash
git clone https://github.com/Litone11/fatura-lens.git && cd fatura-lens
cp .env.example .env
docker compose run --rm api python -m eval.generator --n 50   # synthetic invoices in data/synthetic/
LLM_PROVIDER=fake docker compose up -d --build                # the first build downloads the parsing models
```

1. Open **http://localhost:8000**. The first visit asks you to create an account.
2. Go to **Carregar** and drop some files from `data/synthetic/`. About 15% of them carry a deliberate error, so they end up in **Revisão**.

### 2. Free local model (Apple Silicon)

1. Add these lines to `.env`:

   ```bash
   LLM_PROVIDER=local
   LLM_MODEL=default_model
   LLM_INPUT=text
   LOCAL_LLM_API=openai
   LOCAL_LLM_MODE=plain
   ```

2. Install the dependencies and download the trained adapter (67 MB):

   ```bash
   uv sync --group parsing --group train
   make fetch-adapter
   ```

3. Start each part in its own terminal:

   ```bash
   docker compose up -d db redis api   # database, queue and website
   make serve-local                    # the model, on :8080 (downloads ~1 GB the first time)
   make worker-local                   # reads and checks the invoices
   ```

The worker runs on the Mac rather than in Docker, because Docling parses some documents differently inside the container ([details](docs/roadmap.md#docling-parses-differently-in-docker)).

`make demo-data` builds a fresh set of invoices for a live demo in `data/demo/`, each file named after the expected result.

### 3. With Claude

Set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` in `.env`, then run `docker compose up -d --build`. The model is set by `LLM_MODEL`, and the cost of each invoice is recorded.

### Accounts and ports

- **More accounts:**

  ```bash
  make user EMAIL=ana@empresa.pt NAME="Ana Silva"
  ```

- **Port already in use:** if another Postgres uses port 5432, set `DB_PORT=5433` in `.env`.
- **Deploying on a server:** HTTPS with Caddy and backups are covered in [docs/deploy.md](docs/deploy.md).

## REST API

The website and the API share one app. Interactive docs are at `/docs`, and `X-API-Key` is required when `API_KEY` is set.

| Method | Path | |
|---|---|---|
| `POST` | `/invoices` | upload one or more PDFs or images (multipart `files`) |
| `GET` | `/invoices` | list; filter by `status`, `supplier_nif`, `q`, dates |
| `GET` | `/invoices/{id}` | detail: QR code, extraction, lines, VAT, check results |
| `GET` | `/invoices/{id}/file` · `/pages/{n}` · `/boxes` | original file, rendered page, text positions |
| `POST` | `/invoices/{id}/review` | `approve` (with optional corrections) or `reject` |
| `POST` | `/invoices/{id}/reprocess` | run the pipeline again |
| `GET` | `/review/queue` · `/stats` | review queue, dashboard numbers |
| `GET` | `/export.csv` · `/export.json` | approved invoices for the accounting software |

Approved invoices can also be pushed to an ERP: set `WEBHOOK_URL` and `WEBHOOK_SECRET`.
- **Signature:** each delivery is signed with HMAC-SHA256.
- **Retries:** failed deliveries are retried with backoff, and every attempt is logged.

How to verify the signature: [docs/deploy.md](docs/deploy.md#webhook-verification-erp-side).

## Design decisions

- **Deterministic first, AI second.** What can be read without AI (the QR code, the arithmetic) is never left to the model.
- **Independent sources.** The model never sees the QR values: otherwise it could copy them, and the cross-check would prove nothing. It is told to report what is printed, even when it is inconsistent.
- **Fail closed.** An invoice is approved automatically only when *every* blocking check passes. No QR code means no ground truth, so the invoice goes to review.
- **Read, don't compute.** A model that "fixes" a wrong printed total by adding net + VAT is consistent by construction. So the reported total must also appear in the document text.
- **A small local model, trained by the system itself.** Approved invoices are checked training examples: the auto-approved ones passed the QR and arithmetic checks, and the reviewed ones carry the reviewer's corrections. A 1.7B model fine-tuned on them replaces a large API model at no cost per invoice, with the same checks guarding its mistakes.
- **Provider-agnostic.** Claude, a local model (MLX or Ollama) or the offline fake provider sit behind one interface. You can swap them and compare cost against accuracy.
- **Configurable policy.** Tolerances, severities and anomaly thresholds live in [`config/validation.yaml`](config/validation.yaml); VAT rates, with effective dates, in [`config/vat_rates.yaml`](config/vat_rates.yaml).

## Tech stack

| Layer | Technology |
|---|---|
| API and website | FastAPI, Pydantic v2, Jinja2, plain JavaScript |
| Workers | RQ + Redis |
| Document parsing | Docling with RapidOCR (ONNX); PaddleOCR as an optional fallback |
| QR decoding | pyzbar (zbar), OpenCV, pypdfium2 |
| Extraction | Fine-tuned Qwen3-1.7B on `mlx_lm.server`, any Ollama model, or Claude through the Anthropic SDK |
| Fine-tuning | mlx-lm LoRA |
| Database | PostgreSQL 17, SQLAlchemy 2, Alembic |
| Infra | Docker Compose, Caddy, GitHub Actions |
| Quality | pytest, hypothesis, ruff, mypy (strict) |

<details>
<summary><b>Repository layout and data model</b></summary>

```
api/          FastAPI routes, schemas, upload intake
web/          review website: pages, templates, static files, accounts
worker/       pipeline, RQ jobs, webhooks
core/         QR code, NIF, VAT, parsing, LLM extraction, validation rules, duplicates, anomalies
db/           models and Alembic migrations
eval/         synthetic invoice generator, evaluation, fine-tuning data, demo set
train/        LoRA training config
config/       VAT rates, validation policy, LLM pricing
deploy/ docs/ scripts/ tests/
```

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
users              (id, email, name, password_hash, is_active, last_login_at)
```

Status: `pending → processing → auto_approved | needs_review | duplicate | failed`, and after review `approved | rejected`.

</details>

## Development

```bash
uv sync --group parsing
docker compose up -d db redis
make web                     # migrations + website and API with auto-reload on :8000
uv run python -m worker.main # the worker, in another terminal
make lint typecheck test     # ruff, mypy --strict, unit tests
make test-all                # also the database tests (needs Postgres)
```

CI runs on every push:
- lint, types and the full test suite;
- an offline evaluation that fails on any false auto-approval;
- the Docker image build.

## Roadmap

**Done:**
- QR decoder and parser, NIF and VAT validation;
- parsing pipeline;
- LLM extraction with retries;
- validation engine, duplicates and anomalies;
- API and worker;
- review website with accounts;
- CSV, JSON and webhook export;
- synthetic data generator and evaluation;
- fine-tuned local model.

**Next:**
- make Docker parsing match native parsing;
- check the supplier name against the name already known for each NIF;
- correct line items in the review;
- reconciliation with the e-Fatura list from the Portal das Finanças;
- SAF-T (PT) export;
- e-mail inbox ingestion;
- measure on real invoices;
- the Claude evaluation;
- a public demo.

Details, and where to start in the code: [docs/roadmap.md](docs/roadmap.md).

## Privacy

Invoices contain personal and commercial data.
- **Real invoices** go only in `data/real/`, which is git-ignored and blocked by a pre-commit hook.
- **With the local model,** no document leaves the machine.
- **The tests and the demo data** are synthetic: generated companies, NIFs and amounts.

## License

[MIT](LICENSE)
