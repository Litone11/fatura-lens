import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from core.documents import sha256_hex
from core.extraction.llm import (
    FALLBACK_BETA,
    SYSTEM_PROMPT,
    AnthropicExtractor,
    ExtractionError,
    ExtractionInput,
    FakeExtractor,
    compute_cost,
    get_extractor,
    perturb,
)
from core.extraction.normalize import NormalizationError, normalize, parse_pt_number
from core.extraction.parsing import ParsedDocument
from core.extraction.schemas import ExtractedInvoice, ExtractedLine, ExtractedParty
from core.settings import Settings
from eval.generator.dataset import load_ground_truth

SAMPLE = ExtractedInvoice(
    supplier=ExtractedParty(name="  Exemplo   Lda ", nif="PT 500 000 000", address=None),
    buyer=ExtractedParty(name=None, nif="999999990", address=None),
    doc_type="ft",
    doc_number="FT  2026A/1",
    atcud="ABCDEFGH - 1",
    issue_date="15/01/2026",
    gross_total=12.3,
    tax_total=2.3,
    net_total=10.0,
    lines=[
        ExtractedLine(description="Café", quantity=2, unit_price=0.7, line_total=1.4, vat_rate=13)
    ],
)


# --------------------------------------------------------------------------- normalize


def test_normalize() -> None:
    n = normalize(SAMPLE)
    assert n.supplier_name == "Exemplo Lda"
    assert n.supplier_nif == "500000000"
    assert n.doc_type == "FT"
    assert n.doc_number == "FT 2026A/1"
    assert n.atcud == "ABCDEFGH-1"
    assert n.issue_date == date(2026, 1, 15)
    assert n.gross_total == Decimal("12.30")
    assert n.lines[0].quantity == Decimal("2.0000")
    assert n.lines[0].vat_rate == Decimal("13.00")


def test_normalize_rejects_bad_date() -> None:
    with pytest.raises(NormalizationError, match="issue_date"):
        normalize(SAMPLE.model_copy(update={"issue_date": "next tuesday"}))


@pytest.mark.parametrize(
    ("text", "value"),
    [("1.234,56 €", 1234.56), ("1 234,56", 1234.56), ("1234.56", 1234.56), ("-3,5", -3.5)],
)
def test_parse_pt_number(text: str, value: float) -> None:
    assert parse_pt_number(text) == value


def test_compute_cost() -> None:
    cost = compute_cost("claude-opus-5-5", 1_000_000, 100_000, 200_000, 0)
    assert cost == Decimal("4") + Decimal("2") + Decimal("0.04")
    assert compute_cost("unknown-model", 10, 10) == 0


# --------------------------------------------------------------------------- fake


def test_fake_extractor_returns_ground_truth(synthetic_dir: Path) -> None:
    truth = load_ground_truth(synthetic_dir)[0]
    data = (synthetic_dir / truth.file).read_bytes()
    result = FakeExtractor(synthetic_dir).extract(
        ExtractionInput(data, sha256_hex(data), truth.file, None)
    )
    assert result.invoice == truth.extraction
    assert result.cost_usd == 0


def test_fake_extractor_unknown_document(synthetic_dir: Path) -> None:
    with pytest.raises(ExtractionError, match="no ground truth"):
        FakeExtractor(synthetic_dir).extract(ExtractionInput(b"x", "0" * 64, "x.pdf", None))


def test_fake_extractor_perturbs_some_documents(synthetic_dir: Path) -> None:
    truths = load_ground_truth(synthetic_dir)
    fake = FakeExtractor(synthetic_dir, error_rate=1.0)
    changed = 0
    for t in truths:
        data = (synthetic_dir / t.file).read_bytes()
        result = fake.extract(ExtractionInput(data, t.sha256, t.file, None))
        changed += result.invoice != t.extraction
    assert changed >= len(truths) * 0.8


def test_perturb_is_deterministic() -> None:
    import random

    assert perturb(SAMPLE, random.Random(1)) == perturb(SAMPLE, random.Random(1))


def test_get_extractor(tmp_path: Path) -> None:
    fake = get_extractor(Settings(llm_provider="fake", fake_ground_truth_dir=tmp_path))
    assert fake.name == "fake"


# --------------------------------------------------------------------------- anthropic


class FakeClient:
    """Mimics ``client.beta.messages.parse`` with scripted responses."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self.parse))

    def parse(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.responses.pop(0)


def response(parsed: Any, stop_reason: str = "end_turn", model: str = "claude-opus-5-5") -> Any:
    usage = SimpleNamespace(
        input_tokens=3000,
        output_tokens=800,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(parsed_output=parsed, stop_reason=stop_reason, usage=usage, model=model)


@pytest.fixture
def item(synthetic_dir: Path) -> ExtractionInput:
    truth = load_ground_truth(synthetic_dir)[0]
    data = (synthetic_dir / truth.file).read_bytes()
    return ExtractionInput(
        data, truth.sha256, truth.file, ParsedDocument("# Fatura\n...", 1, "docling")
    )


def settings(**overrides: Any) -> Settings:
    return Settings(llm_provider="anthropic", **overrides)


def test_anthropic_request_shape(item: ExtractionInput) -> None:
    client = FakeClient([response(SAMPLE)])
    result = AnthropicExtractor(settings(llm_effort="low"), client).extract(item)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_format"] is ExtractedInvoice
    assert call["output_config"] == {"effort": "low"}
    assert call["betas"] == [FALLBACK_BETA]
    assert call["fallbacks"] == "default"
    assert call["system"][0]["text"] == SYSTEM_PROMPT
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    content = call["messages"][0]["content"]
    assert [c["type"] for c in content] == ["image", "text", "text"]
    assert "<document>" in content[1]["text"]
    # the QR payload must never reach the model
    assert "A:" not in json.dumps(content[1:])
    assert result.normalized.supplier_nif == "500000000"
    assert result.input_tokens == 3000
    assert result.cost_usd == compute_cost("claude-opus-5-5", 3000, 800)


def test_anthropic_text_only(item: ExtractionInput) -> None:
    client = FakeClient([response(SAMPLE)])
    AnthropicExtractor(settings(llm_input="text"), client).extract(item)
    assert [c["type"] for c in client.calls[0]["messages"][0]["content"]] == ["text", "text"]


def test_anthropic_retries_invalid_output(item: ExtractionInput) -> None:
    bad = SAMPLE.model_copy(update={"issue_date": "31 de janeiro"})
    client = FakeClient([response(bad), response(None, "max_tokens"), response(SAMPLE)])
    result = AnthropicExtractor(settings(llm_max_retries=2), client).extract(item)
    assert result.attempts == 3
    assert result.input_tokens == 9000
    assert "issue_date" in client.calls[1]["messages"][0]["content"][-1]["text"]


def test_anthropic_gives_up(item: ExtractionInput) -> None:
    client = FakeClient([response(None), response(None)])
    with pytest.raises(ExtractionError, match="after 2 attempts"):
        AnthropicExtractor(settings(llm_max_retries=1), client).extract(item)


def test_anthropic_refusal(item: ExtractionInput) -> None:
    client = FakeClient([response(None, "refusal")])
    with pytest.raises(ExtractionError, match="declined") as excinfo:
        AnthropicExtractor(settings(), client).extract(item)
    assert not excinfo.value.retryable


@pytest.mark.llm
def test_real_anthropic_extraction(item: ExtractionInput, synthetic_dir: Path) -> None:
    """Opt-in (-m llm): one real API call on a synthetic invoice."""
    from core.extraction.parsing import get_parser

    parsed = get_parser().parse(item.data, item.filename)
    real = ExtractionInput(item.data, item.sha256, item.filename, parsed)
    result = AnthropicExtractor(Settings(llm_provider="anthropic")).extract(real)
    truth = next(t for t in load_ground_truth(synthetic_dir) if t.sha256 == item.sha256)
    assert result.normalized.gross_total == Decimal(str(truth.extraction.gross_total)).quantize(
        Decimal("0.01")
    )


@pytest.mark.parametrize(
    ("written", "code"),
    [
        ("FT", "FT"),
        ("ft", "FT"),
        ("FT FATURA", "FT"),
        ("FS - Fatura simplificada", "FS"),
        ("Fatura simplificada", "FS"),
        ("Fatura-Recibo", "FR"),
        ("Nota de crédito", "NC"),
        ("Fatura", "FT"),
        (None, None),
        ("", None),
    ],
)
def test_doc_type_codes(written: str | None, code: str | None) -> None:
    from core.extraction.normalize import _doc_type

    assert _doc_type(written) == code
