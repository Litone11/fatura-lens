# Evaluation

How FaturaLens is measured, what the numbers are, and how to reproduce them. The summary
table lives in the [README](../README.md#results).

## Datasets

- **Synthetic:** 500+ invoices generated with `Faker(pt_PT)`, `reportlab` and valid fiscal QR codes ([`eval/generator`](../eval/generator)). They use 4 layouts (classic, modern, till receipt, minimal), with varying fonts, rotation, noise, blur and JPEG artefacts; about 30% are "scans". Each has full ground truth.
- **Injected errors:** about 15% of the invoices carry one deliberate error:
  - invalid NIF;
  - future date;
  - wrong VAT rate;
  - printed total different from the QR code;
  - line sum mismatch;
  - buyer NIF mismatch;
  - missing QR code;
  - duplicate.
- **Held-out layout:** 150 invoices in a fifth layout (`boxed`) that no model was trained on, to measure generalisation.
- **Real invoices:** not measured yet. They would live in `data/real/`, which is git-ignored and blocked by a pre-commit hook.

## The deterministic layer on its own

The fake provider returns the ground truth with a given rate of simulated reading mistakes: wrong total, a wrong NIF digit, a wrong line amount, a swapped date. It runs on 500 synthetic invoices and needs no model:

| Simulated LLM misreads | Header accuracy | Auto-approval (clean invoices) | False auto-approvals | Error recall | Duplicate recall |
|---|---|---|---|---|---|
| 0% | 100.0% | 100.0% | **0 / 500** | 100% | 100% |
| 5% | 99.6% | 94.7% | **0 / 500** | 100% | 100% |
| 20% | 98.6% | 80.0% | **0 / 500** | 100% | 100% |

- **Every value-changing misread is caught.** A misread that changes a value the QR code or the arithmetic can check never gets approved. A bad extraction only lowers the auto-approval rate; it never puts wrong data in the ERP.
- **QR decoding:** the QR code was decoded from 100% of the documents that carry one, scans included.
- **In CI:** this benchmark runs on every push, and the build fails on any false auto-approval.

## Local model: fine-tuned Qwen3-1.7B

`Qwen3-1.7B` (4-bit) was fine-tuned with LoRA ([mlx-lm](https://github.com/ml-explore/mlx-lm), 17 M trainable parameters, about 2 h on a 16 GB Apple M5) on about 1,050 synthetic invoices.
- **Training layouts:** the base layouts plus a randomised layout with varied labels, fonts, number and date formats, currencies and distractor text ([`eval/generator/styled.py`](../eval/generator/styled.py)).
- **Unseen test documents:** the 500-invoice evaluation set uses a different seed, and the last row of the table uses the held-out `boxed` layout.

| Model | Test set | Header accuracy | Line accuracy | Auto-approval (clean) | False auto-approvals | Error recall | LLM time p50 | Cost |
|---|---|---|---|---|---|---|---|---|
| qwen3:4b-instruct, generic (Ollama, schema-constrained) | 50 synthetic | 92.5% | 93.0% | 53.3% | 0 / 50 | 100% | 17.3 s | $0 |
| **Qwen3-1.7B + FaturaLens LoRA** (MLX) | same 50 | **99.1%** | **99.7%** | **93.3%** | 0 / 50 | 100% | **5.5 s** | $0 |
| **Qwen3-1.7B + FaturaLens LoRA** (MLX) | 500 synthetic | 98.8% | 98.8% | 89.1% | **0 / 500** | 100% | 5.7 s | $0 |
| **Qwen3-1.7B + FaturaLens LoRA** (MLX) | 150, unseen layout | 97.9% | 98.4% | 77.4% | **0 / 150** | 100% | 5.7 s | $0 |

What the numbers show:
- **Half the size, 3× faster, more accurate.** The generic 4B model's mistakes are all caught by the validation. They are still frequent enough (buyer NIF digits, line amounts) to send half the clean invoices to review, and it writes 50% more tokens.
- **Scans are the limit, not the model.**

  | Clean invoices auto-approved | Synthetic set | Unseen layout |
  |---|---|---|
  | Digital | 97% | 96% |
  | Scans | 69% | 52% |

  OCR misreads digits, and the validation correctly refuses numbers that do not add up.
- **What the evaluation caught.** In the first run, the fine-tuned model twice reported net + VAT instead of a deliberately wrong printed total. Everything then agreed with the QR code, so 2 of the 500 wrong invoices were auto-approved. The grounding check now requires the reported total to be printed in the document text: it catches both and flags no clean invoice.

### Known limitation: the supplier name

The supplier name is not in the QR code, so nothing cross-checks it. In the 500-invoice run, 9 invoices were auto-approved with a supplier name that differs from the truth:
- 3 only by a final ".";
- 3 by an OCR typo or a different word order;
- 3 because the customer's name was read as the supplier's.

On the unseen layout it was 2 of 150, both the customer's name. Suppliers are stored by NIF and keep the first name read; checking each new name against it is planned (see the [roadmap](roadmap.md#supplier-name-check)).

## Reproduce

```bash
uv sync --group parsing --group train   # mlx-lm needs Apple Silicon
make eval-data                          # 500 synthetic invoices in data/synthetic
make fetch-adapter                      # trained adapter from the GitHub release (67 MB)
make serve-local                        # OpenAI-compatible server on :8080 (base model ~1 GB on first use)
make eval-local                         # in another terminal: the fine-tuned rows above
make eval                               # the deterministic benchmark (fake provider)
```

Two other setups:
- **Without a Mac:** any Ollama model works through the same provider (`LOCAL_LLM_API=ollama`). `LOCAL_LLM_MODE=constrained` constrains decoding to the JSON schema.
- **With Claude:**

  ```bash
  python -m eval.run_eval --provider anthropic --limit 100 --update-readme
  ```

  `--max-cost` stops the run when a budget is reached. This run has not been done yet.

`--extraction-cache <dir>` stores each model answer, so changes to the validation rules can be scored again without calling the model.

## Train the model yourself

```bash
make finetune-data    # 2,000 train + 150 validation invoices, OCR'd once into a parse cache
make finetune         # LoRA with train/lora_qwen3_1.7b.yaml
uv run python -m eval.finetune --from-db   # also learn from your approved invoices (corrections applied)
```

The system labels its own training data:
- every auto-approved invoice passed the QR and arithmetic checks;
- every reviewed invoice carries the reviewer's corrections.

So real documents can be added without anyone typing labels, and they never leave the machine.

## Parsing speed

On the same Mac, digital PDFs parse in 0.3–0.7 s each and scans in about 1.7 s, against 5.3 s with the defaults and with the same read rate. The speed-up comes from two Docling settings: RapidOCR on ONNX Runtime with the "tiny" models, and the fast TableFormer mode.

`python -m eval.parse_cache` parses a dataset once, in parallel, so evaluation and training reuse the results.
