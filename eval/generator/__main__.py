"""CLI: ``python -m eval.generator --n 500 --seed 42 --out data/synthetic``."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from core.vat import get_vat_table
from eval.generator.dataset import generate_dataset


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic Portuguese invoices.")
    parser.add_argument("--n", type=int, default=100, help="number of documents")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--error-rate", type=float, default=0.15)
    parser.add_argument("--scan-rate", type=float, default=0.3)
    args = parser.parse_args(argv)

    started = time.perf_counter()
    generate_dataset(
        args.n,
        args.out,
        get_vat_table(),
        seed=args.seed,
        error_rate=args.error_rate,
        scan_rate=args.scan_rate,
    )
    elapsed = time.perf_counter() - started
    manifest = json.loads((args.out / "manifest.json").read_text())
    print(f"Generated {args.n} invoices in {args.out} ({elapsed:.1f}s)")
    print(
        json.dumps({k: manifest[k] for k in ("errors", "layouts", "variants", "regions")}, indent=2)
    )


if __name__ == "__main__":
    main()
