import json
from pathlib import Path

from core.extraction.parsing import CachedParser, ParsedDocument
from core.extraction.prompting import LOCAL_SYSTEM_PROMPT
from core.extraction.schemas import ExtractedInvoice
from eval.finetune import apply_corrections, example, main, synthetic_examples
from eval.generator.dataset import load_ground_truth


def fill_cache(data_dir: Path) -> None:
    cache = CachedParser(lambda: None, data_dir / ".parsed")  # type: ignore[arg-type,return-value]
    for t in load_ground_truth(data_dir)[:5]:
        cache.put((data_dir / t.file).read_bytes(), ParsedDocument(f"text of {t.id}", 1, "stub"))


def test_example_format() -> None:
    answer = ExtractedInvoice.model_validate({"supplier": {"nif": "500000000"}, "buyer": {}})
    ex = example("DOC", answer)
    roles = [m["role"] for m in ex["messages"]]
    assert roles == ["system", "user", "assistant"]
    assert ex["messages"][0]["content"] == LOCAL_SYSTEM_PROMPT
    assert json.loads(ex["messages"][2]["content"]) == {
        "supplier": {"nif": "500000000"},
        "buyer": {},
        "vat_summary": [],
        "lines": [],
    }


def test_apply_corrections() -> None:
    fixed = apply_corrections(
        {"supplier": {"nif": "1"}, "gross_total": 10.0},
        {"supplier_nif": "500000000", "gross_total": "12.30", "unknown": 1},
    )
    assert fixed == {"supplier": {"nif": "500000000"}, "gross_total": "12.30"}


def test_synthetic_examples_use_cache_only(synthetic_dir: Path, tmp_path: Path) -> None:
    import shutil

    data = tmp_path / "data"
    shutil.copytree(synthetic_dir, data)
    fill_cache(data)
    rows = list(synthetic_examples(data))
    assert len(rows) == 5  # documents missing from the cache are skipped
    assert rows[0]["messages"][1]["content"].startswith("<document>\ntext of")

    main(["--train", str(data), "--valid", str(data), "--out", str(tmp_path / "ft")])
    lines = (tmp_path / "ft" / "train.jsonl").read_text().splitlines()
    assert len(lines) == 5
    ExtractedInvoice.model_validate_json(json.loads(lines[0])["messages"][-1]["content"])
