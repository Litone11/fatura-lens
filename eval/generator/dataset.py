"""Generate a synthetic dataset: documents + one ground-truth JSON per document."""

from __future__ import annotations

import copy
import json
import random
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from core.documents import sha256_hex
from core.extraction.schemas import ExtractedInvoice
from core.qr.schema import FiscalRegion
from core.vat import VatTable
from eval.generator.builder import ERROR_TYPES, InvoiceFactory, SynthInvoice
from eval.generator.render import LAYOUTS
from eval.generator.scan import to_scan
from eval.generator.styled import boxed, styled

ALL_LAYOUTS = {**LAYOUTS, "styled": styled, "boxed": boxed}
DEFAULT_LAYOUTS = ("classic", "modern", "minimal")
# training mix: the original templates plus many randomised ones; "boxed" is held out
TRAIN_LAYOUTS = ("classic", "modern", "minimal", "styled", "styled", "styled")

ExpectedStatus = Literal["auto_approved", "needs_review", "duplicate"]


class GroundTruth(BaseModel):
    id: str
    file: str
    sha256: str
    layout: str
    variant: Literal["digital", "scan"]
    region: FiscalRegion
    supplier_nif_valid: bool
    extraction: ExtractedInvoice
    qr_payload: str | None
    injected_error: str | None
    expected_status: ExpectedStatus
    duplicate_of: str | None = None


def load_ground_truth(directory: Path) -> list[GroundTruth]:
    return [
        GroundTruth.model_validate_json(p.read_text())
        for p in sorted(directory.glob("*_[0-9][0-9][0-9][0-9][0-9].json"))
    ]


def generate_dataset(
    n: int,
    out: Path,
    vat_table: VatTable,
    *,
    seed: int = 42,
    error_rate: float = 0.15,
    scan_rate: float = 0.3,
    today: date | None = None,
    layouts: tuple[str, ...] = DEFAULT_LAYOUTS,
    receipt_rate: float = 0.7,
    id_prefix: str = "inv",
) -> list[GroundTruth]:
    rng = random.Random(seed)
    factory = InvoiceFactory(vat_table, rng, today=today)
    out.mkdir(parents=True, exist_ok=True)
    clean: list[tuple[str, SynthInvoice, str]] = []  # (id, invoice, layout)
    truths: list[GroundTruth] = []

    for index in range(1, n + 1):
        doc_id = f"{id_prefix}_{index:05d}"
        error = rng.choice(ERROR_TYPES) if rng.random() < error_rate else None
        if error == "duplicate" and not clean:
            error = None
        duplicate_of = None
        if error == "duplicate":
            duplicate_of, original, original_layout = rng.choice(clean)
            inv = copy.deepcopy(original)
            layout = rng.choice([n for n in (*layouts, "receipt") if n != original_layout])
        else:
            inv = factory.invoice(error)
            receipt_like = inv.doc_type == "FS" and rng.random() < receipt_rate
            layout = "receipt" if receipt_like else rng.choice(layouts)

        pdf = ALL_LAYOUTS[layout](inv)
        variant: Literal["digital", "scan"] = "scan" if rng.random() < scan_rate else "digital"
        if variant == "scan":
            data, ext = to_scan(pdf, rng, as_pdf=rng.random() < 0.5)
        else:
            data, ext = pdf, "pdf"
        path = out / f"{doc_id}.{ext}"
        path.write_bytes(data)

        expected: ExpectedStatus = (
            "duplicate" if error == "duplicate" else "needs_review" if error else "auto_approved"
        )
        truth = GroundTruth(
            id=doc_id,
            file=path.name,
            sha256=sha256_hex(data),
            layout=layout,
            variant=variant,
            region=inv.region,
            supplier_nif_valid=error != "invalid_issuer_nif",
            extraction=inv.extraction(),
            qr_payload=inv.qr_payload,
            injected_error=error,
            expected_status=expected,
            duplicate_of=duplicate_of,
        )
        (out / f"{doc_id}.json").write_text(truth.model_dump_json(indent=2))
        truths.append(truth)
        if error is None:
            clean.append((doc_id, inv, layout))

    summary = {
        "n": n,
        "seed": seed,
        "error_rate": error_rate,
        "scan_rate": scan_rate,
        "errors": Counter(t.injected_error or "none" for t in truths),
        "layouts": Counter(t.layout for t in truths),
        "variants": Counter(t.variant for t in truths),
        "regions": Counter(t.region for t in truths),
    }
    (out / "manifest.json").write_text(json.dumps(summary, indent=2))
    return truths
