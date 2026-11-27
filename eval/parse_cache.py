"""Pre-parse a dataset with Docling in parallel and fill the parse cache.

    python -m eval.parse_cache --data data/synthetic --workers 3

Each worker process loads its own Docling models (~1.5 GB RAM each).
"""

from __future__ import annotations

import argparse
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from core.extraction.parsing import CachedParser, DocumentParser

_parser: CachedParser | None = None


def _init(cache_dir: str) -> None:
    global _parser
    from core.extraction.parsing import DoclingParser

    def factory() -> DocumentParser:
        return DoclingParser()

    _parser = CachedParser(factory, Path(cache_dir))


def _parse(path: str) -> tuple[str, float]:
    assert _parser is not None
    started = time.perf_counter()
    data = Path(path).read_bytes()
    _parser.parse(data, Path(path).name)
    return path, time.perf_counter() - started


def default_cache_dir(data_dir: Path) -> Path:
    return data_dir / ".parsed"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=Path("data/synthetic"))
    ap.add_argument("--cache", type=Path, default=None)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)

    cache = args.cache or default_cache_dir(args.data)
    probe = CachedParser(lambda: None, cache)  # type: ignore[arg-type,return-value]
    files = sorted(
        p for p in args.data.iterdir() if p.is_file() and p.suffix in (".pdf", ".jpg", ".png")
    )[: args.limit]
    todo = [p for p in files if not probe.path_for(p.read_bytes()).exists()]
    print(f"{len(files)} documents, {len(files) - len(todo)} already cached, {len(todo)} to parse")
    started = time.perf_counter()
    with ProcessPoolExecutor(args.workers, initializer=_init, initargs=(str(cache),)) as pool:
        for done, future in enumerate(as_completed(pool.submit(_parse, str(p)) for p in todo), 1):
            future.result()
            if done % 50 == 0 or done == len(todo):
                rate = done / (time.perf_counter() - started)
                print(f"  {done}/{len(todo)} ({rate * 60:.0f} docs/min)", flush=True)


if __name__ == "__main__":
    main()
