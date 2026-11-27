"""Build the fine-tuning dataset (chat JSONL for ``mlx_lm.lora``).

Sources:
* synthetic datasets (document text from the parse cache + generator ground truth);
* ``--from-db``: real invoices that were auto-approved (every check passed against the
  QR code) or approved by a reviewer, with the reviewer's corrections applied. The
  system labels its own training data; real invoices never leave the machine.

    python -m eval.finetune --train data/train --valid data/valid --out data/finetune
"""

from __future__ import annotations

import argparse
import json
import random
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from core.extraction.parsing import CachedParser, DocumentParser
from core.extraction.prompting import build_messages, target_json
from core.extraction.schemas import ExtractedInvoice
from eval.generator.dataset import load_ground_truth

_CORRECTION_PATHS = {
    "supplier_nif": ("supplier", "nif"),
    "supplier_name": ("supplier", "name"),
    "buyer_nif": ("buyer", "nif"),
    "doc_number": ("doc_number",),
    "atcud": ("atcud",),
    "doc_type": ("doc_type",),
    "issue_date": ("issue_date",),
    "due_date": ("due_date",),
    "net_total": ("net_total",),
    "tax_total": ("tax_total",),
    "gross_total": ("gross_total",),
}


def example(document_text: str, answer: ExtractedInvoice) -> dict[str, Any]:
    return {
        "messages": [
            *build_messages(document_text),
            {"role": "assistant", "content": target_json(answer)},
        ]
    }


def _no_parser() -> DocumentParser:
    raise RuntimeError("document not in the parse cache: run `python -m eval.parse_cache` first")


def synthetic_examples(data_dir: Path) -> Iterator[dict[str, Any]]:
    cache = CachedParser(_no_parser, data_dir / ".parsed")
    for truth in load_ground_truth(data_dir):
        parsed = cache.get((data_dir / truth.file).read_bytes())
        if parsed is None or not parsed.markdown.strip():
            continue
        yield example(parsed.markdown, truth.extraction)


def apply_corrections(extraction: dict[str, Any], corrections: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(json.dumps(extraction))
    for field, value in corrections.items():
        path = _CORRECTION_PATHS.get(field)
        if path is None:
            continue
        node = data
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = value
    return data


def database_examples() -> Iterator[dict[str, Any]]:
    from sqlalchemy import select

    from db.models import Invoice, InvoiceStatus
    from db.session import session_scope

    with session_scope() as session:
        invoices = session.scalars(
            select(Invoice).where(
                Invoice.status.in_((InvoiceStatus.AUTO_APPROVED, InvoiceStatus.APPROVED)),
                Invoice.extraction.is_not(None),
                Invoice.parsed_text.is_not(None),
            )
        ).all()
        for invoice in invoices:
            assert invoice.extraction is not None
            assert invoice.parsed_text is not None
            fixed = apply_corrections(invoice.extraction, invoice.corrections or {})
            try:
                answer = ExtractedInvoice.model_validate(fixed)
            except ValueError:
                continue
            yield example(invoice.parsed_text, answer)


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--train", type=Path, nargs="+", default=[Path("data/train")])
    ap.add_argument("--valid", type=Path, nargs="+", default=[Path("data/valid")])
    ap.add_argument("--from-db", action="store_true", help="add approved real invoices to train")
    ap.add_argument("--out", type=Path, default=Path("data/finetune"))
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)

    train = [ex for d in args.train for ex in synthetic_examples(d)]
    if args.from_db:
        real = list(database_examples())
        print(f"{len(real)} approved invoices from the database")
        train += real * 3  # up-weight real documents
    valid = [ex for d in args.valid for ex in synthetic_examples(d)]
    random.Random(args.seed).shuffle(train)
    write_jsonl(args.out / "train.jsonl", train)
    write_jsonl(args.out / "valid.jsonl", valid)
    print(f"wrote {len(train)} train / {len(valid)} valid examples to {args.out}")


if __name__ == "__main__":
    main()
