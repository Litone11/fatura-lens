# Future work

Notes for the next round of changes: what is weak today, how the review UI could improve, and which new features are worth exploring. The [README roadmap](../README.md#roadmap) tracks what has been built. This file covers what could come next.

Each item gives the reason, where to start in the code, and what "done" looks like. Tick the boxes as items land.

_State on 2026-11-27: every README phase is built, the review website replaced the Streamlit prototype, CI is green, and the local fine-tuned model is the default free setup. Nothing has been tested yet on real invoices, the Claude evaluation has not been run, and the app is not deployed in the cloud._

---

## Suggested order

1. [Docling parses differently in Docker](#docling-parses-differently-in-docker): this blocks a trustworthy cloud deploy.
2. [Website next steps](#next-steps): correcting line items and bulk actions.
3. [Supplier-name check](#supplier-name-check): the last known way a wrong value gets auto-approved.
4. [Run the local model outside Apple Silicon](#run-the-fine-tuned-model-outside-apple-silicon), then the [cloud deploy](#cloud-deploy-and-demo).
5. [Local-first with Claude as fallback](#local-first-claude-as-fallback): only after the Claude evaluation has been run.
6. [e-Fatura reconciliation](#e-fatura-reconciliation): the most useful new feature for a Portuguese business.

---

## Known issues

### Docling parses differently in Docker

- [ ] Make Docker parsing match macOS, or measure and document the gap.

**Why it matters.** The same PDF gives different Docling markdown in the Docker worker (linux/arm64, CPU torch) and natively on the Mac.
- In a 20-invoice sample, the Docker text never matched the Mac text, and 4 of 20 lost the `ATCUD: …` line printed under the QR code.
- When that line is missing, the model invents an ATCUD. `cross.atcud` catches it, so the invoice goes to review. That is safe, but Docker auto-approves fewer invoices than the Mac-measured numbers in the README.

**Already ruled out:**
- package versions: docling 2.154.0, docling-parse 7.28.0, rapidocr 3.10.0, onnxruntime 1.32.0 on both sides;
- layout weights: the same `docling-layout-heron` snapshot;
- device: Mac CPU and Mac MPS give the same output;
- page rendering: pypdfium2 renders the page correctly in the container.

**Next steps:**
- Compare the layout clusters (labels, confidences) for `data/synthetic/inv_00041.pdf` on both sides.
- Compare the docling-parse text cells.
- Install fonts in the image (`fonts-dejavu`, `fonts-liberation`).
- Check whether `docling-tools models download` in the `Dockerfile` makes Docker use different models (the container also has `docling-layout-heron-onnx`).

**Workaround until then:** run the worker natively with `make worker-local`, and start compose without its worker (`docker compose up -d db redis api`).

**Done when:** the ATCUD line survives in Docker on the same sample, and a Docker-side evaluation subset is in the README.

### Supplier-name check

- [ ] Check the extracted supplier name against the name already known for that NIF.

**Why.** The supplier name is not in the QR code, so nothing cross-checks it. In 9 of 500 synthetic invoices, the model returned a slightly different name and the invoice was still auto-approved:
- 3 had a trailing ".";
- 3 had a typo or a different word order;
- 3 had the customer's name.

**Where.**
- `core/validation/rules.py`: a new rule.
- `core/anomalies.py`: supplier history.
- The `suppliers` table already stores the first name read for each NIF.

**Done when:**
- A fuzzy match (`rapidfuzz`, after normalising punctuation and legal suffixes such as "Lda", "Unipessoal" and "S.A.") passes the 3 punctuation cases.
- The customer-name case is flagged: the name equals `buyer_name`, or it fits the buyer better than the supplier.
- An unknown NIF raises only the existing `anomaly.unknown_supplier`.

### Scans auto-approve far less often

- [ ] Raise the clean auto-approval rate for scans, which is 69% against 97% for digital PDFs.

**Why.** OCR errors in amounts and NIFs propagate to the extraction.

**Options:**
- a larger RapidOCR model only when a page has no text layer (`DoclingParser(ocr_model_size=...)`);
- image clean-up before OCR (deskew, contrast);
- a small vision-language model that reads the image directly (see [Model](#model)).

**Done when:** scans reach at least 85% clean auto-approval with 0 false auto-approvals on `data/synthetic` and `data/test_boxed`.

### Never measured on real invoices

- [ ] Run the pipeline on a handful of real, anonymised invoices.

**Why.** Everything so far is synthetic: real layouts, stamps, handwriting and multi-page invoices will show new failure modes.

**Done when:**
- `data/real/` (git-ignored) has around 30 invoices with hand-written ground truth;
- `eval.run_eval --data data/real` reports results;
- the README states the real-world numbers next to the synthetic ones.

---

## Frontend (review website)

**Today.** The Streamlit prototype was replaced by a server-rendered website on the same
FastAPI app (`web/`: Jinja2 templates, one stylesheet, a little plain JavaScript, no build
step). Pages, in Portuguese:
- **Entrar / Criar a primeira conta**: accounts with scrypt-hashed passwords, signed session cookie, CSRF tokens on every form, sign-in throttling. More accounts: `python -m web.users`.
- **Painel**: totals, auto-approval rate, value approved, invoices per day (last 30 days), why invoices go to review, the queue and the latest invoices.
- **Faturas**: tabs per status, search, date filter, pagination, CSV/JSON export.
- **Fatura**: the document with each value that matches the QR code ticked and each mismatch outlined (click a field or a problem to find it on the page), failed checks explained in plain Portuguese, QR code vs value read, corrections with "use the QR value", line items, VAT summary, history (who approved or rejected, when, with notes), technical details.
- **Revisão**: the queue; after each decision the next invoice opens.
- **Carregar**: drag and drop, live progress until each invoice is decided.

Already done from the previous list: Portuguese everywhere, live progress after upload, readable check names, jump to the next queue item, empty states, click a field to see it on the page, explain auto-approvals, accessibility basics (text labels next to every colour, keyboard focus, reduced motion, dark mode).

### Next steps

- [ ] **Correct line items, not just the header.** The decision form covers header fields only. Make the line and VAT tables editable and send them with the decision; the API (`api/routes/review.py`) and `review_tasks` need to accept them.
- [ ] **Bulk actions.** Reject or approve several duplicates at once from the queue.
- [ ] **Account management in the website.** Today accounts are created with `python -m web.users`. Add an admin page (invite, disable, reset password) and roles (reviewer, admin).
- [ ] **Keyboard shortcuts in the queue** (approve, reject, skip), with a visible list of them.
- [ ] **Supplier pages.** All invoices of one NIF, its usual amounts, and the name history (ties in with the [supplier-name check](#supplier-name-check)).
- [ ] **Browser tests.** The pages are covered by `TestClient` tests (`tests/web/`); add a few Playwright runs for the JavaScript parts (marks, upload progress).

### Dashboard

- [ ] Spend per supplier and per VAT rate, for a chosen period.
- [ ] Pipeline health: parsing and LLM latency (p50/p95) and failures.

---

## New features

### e-Fatura reconciliation

- [ ] Import the purchase-invoice list exported from the Portal das Finanças (e-Fatura) and match it against FaturaLens.

**Why.** It answers two questions an accountant asks every month:
- which invoices the AT knows about that we never received;
- which invoices we processed that the supplier never reported.

The match key is supplier NIF + ATCUD, falling back to NIF + number + date + total.

**Where.** A new `core/reconcile.py`, an upload endpoint, and a reconciliation page in the UI.

### More ways in

- [ ] **E-mail inbox ingestion.** Poll an IMAP mailbox (or a Gmail label) and upload the PDF and image attachments. Store the message id so the same mail is not processed twice.
- [ ] **Watched folder or cloud drive.** Process new files that appear in a folder (local, Google Drive, Dropbox).
- [ ] **Phone photo.** Add `capture="environment"` to the upload input so phones open the camera; a small PWA would come later.
- [ ] **Several invoices in one PDF.** Split pages into documents when a PDF has more than one QR code.

### More validation

- [ ] **ATCUD series.** For each supplier series, track the sequence numbers seen and flag gaps or repeats.
- [ ] **Credit notes.** Link an NC/ND to the invoice it corrects (the reference is usually printed on it), and show the net amount per invoice.
- [ ] **Payments.** Track due dates and paid / unpaid status. Add an "overdue" view and an optional reminder.
- [ ] **Expense categories.** Suggest an accounting category per line or per invoice, learned from the corrections reviewers make.

### Export and integrations

- [ ] **SAF-T (PT) export** of approved purchase invoices.
- [ ] **Accounting software connectors.** Candidates include TOConline, Moloni, InvoiceXpress, PHC and Primavera; first check which ones expose a usable purchases API. The signed webhook (`worker/webhooks.py`) is the generic path in the meantime.

### Model

- [ ] **Run the fine-tuned model outside Apple Silicon.**<a id="run-the-fine-tuned-model-outside-apple-silicon"></a> The adapter runs through `mlx_lm.server`, which needs a Mac. For a Linux VM:
  1. merge it with `mlx_lm.fuse`;
  2. convert it to GGUF;
  3. serve it with llama.cpp or Ollama, which the `local` provider already supports.

  Then re-measure it with `make eval-local`.
- [ ] **Local first, Claude as fallback.**<a id="local-first-claude-as-fallback"></a> Run the free local model first, and call Claude only when validation fails on fields Claude might read better. Most invoices would cost nothing; the hard ones would get the strong model.
  - Needs the Claude evaluation first (`ANTHROPIC_API_KEY`, and approval of the roughly $20–30 cost for 500 invoices) to know how much it helps.
- [ ] **Retrain on real approved invoices.** Every approved invoice, plus the reviewers' corrections, is a training example.
  - Add an export from the database to the `make finetune-data` format.
  - Anonymise names and addresses.
  - Re-train once a few hundred real invoices exist.
- [ ] **Vision model for scans.** Try a small vision-language model that reads the page image directly, without OCR, and compare it with Docling + OCR on the scan subset.

### Platform

- [ ] **Accounts:** multi-tenant accounts, login, and roles (reviewer, admin), with an audit log of every review action.
- [ ] **Notifications:** e-mail or Slack when the review queue grows or an invoice fails.
- [ ] **Data retention:** a retention policy, deletion on request, and encryption at rest for stored files (invoices contain personal data).
- [ ] **Cloud deploy and demo.**<a id="cloud-deploy-and-demo"></a> Deploy on a VM (`docker-compose.prod.yml`, `docs/deploy.md`) and record a short demo video.

---

## Housekeeping

- [ ] **Slimmer worker image.** It is about 5.4 GB, mostly CPU torch and the Docling models. Check whether Docling can run its models on ONNX Runtime alone.
- [ ] **Local database reset.** The local database still holds test invoices from development. `docker compose down -v` wipes it, but it deletes every invoice in the volume.
- [ ] **Training checkpoints.** `models/` keeps about 400 MB of intermediate training checkpoints (`0000100_adapters.safetensors` …). Only `adapters.safetensors` and `adapter_config.json` are needed.
