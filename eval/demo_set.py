"""Build a fresh set of invoices for a live demo: two that pass every check and one per kind
of problem, named after what should happen. Every run uses a new seed, so the files are
always new to the database (the same file uploaded twice is recognised and not re-read).

    uv run python -m eval.demo_set          # -> data/demo/
"""

from __future__ import annotations

import argparse
import random
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from core.vat import get_vat_table
from eval.generator.dataset import GroundTruth, generate_dataset

Pick = Callable[[GroundTruth], bool]


def _error(kind: str) -> Pick:
    return lambda t: t.injected_error == kind and t.variant == "digital"


# (file name, which generated invoice, what the audience should see)
CASES: list[tuple[str, Pick, str]] = [
    (
        "1_aprovada_pdf",
        lambda t: t.injected_error is None and t.variant == "digital",
        "aprovada automaticamente",
    ),
    (
        "2_aprovada_digitalizada",
        lambda t: t.injected_error is None and t.variant == "scan",
        "aprovada automaticamente (uma digitalização pode, às vezes, ir para revisão)",
    ),
    ("3_total_impresso_errado", _error("printed_total_mismatch"), "para rever: total não confere"),
    ("4_nif_cliente_errado", _error("qr_buyer_mismatch"), "para rever: NIF do cliente"),
    ("5_sem_qr_code", _error("missing_qr"), "para rever: sem QR code"),
    ("6_data_no_futuro", _error("future_date"), "para rever: data no futuro"),
    ("7_iva_taxa_errada", _error("wrong_vat_rate"), "para rever: taxa de IVA"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("data/demo"))
    parser.add_argument("--seed", type=int, default=None, help="default: a new one each run")
    args = parser.parse_args()
    seed = args.seed if args.seed is not None else random.randrange(1_000_000)

    with tempfile.TemporaryDirectory() as tmp:
        truths = generate_dataset(
            120, Path(tmp), get_vat_table(), seed=seed, error_rate=0.5, scan_rate=0.3
        )
        by_id = {t.id: t for t in truths}
        if args.out.exists():
            shutil.rmtree(args.out)
        args.out.mkdir(parents=True)

        plan: list[tuple[str, GroundTruth, str]] = []
        for name, pick, expected in CASES:
            found = next((t for t in truths if pick(t)), None)
            if found is not None:
                plan.append((name, found, expected))
        duplicate = next(
            (t for t in truths if t.injected_error == "duplicate" and t.duplicate_of in by_id),
            None,
        )
        if duplicate is not None and duplicate.duplicate_of is not None:
            original = by_id[duplicate.duplicate_of]
            plan.append(("8a_original", original, "aprovada automaticamente"))
            plan.append(("8b_repetida_da_8a", duplicate, "para rever: possível duplicado"))

        print(f"Faturas de demonstração em {args.out}/ (seed {seed}):\n")
        for name, truth, expected in plan:
            source = Path(tmp) / truth.file
            target = args.out / f"{name}{source.suffix}"
            shutil.copyfile(source, target)
            print(f"  {target.name:<34} {expected}")
    print("\nCarregue-as em http://localhost:8000/carregar (pode arrastar a pasta toda).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
