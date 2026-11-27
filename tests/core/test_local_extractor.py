import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from core.extraction.llm import ExtractionError, ExtractionInput, get_extractor
from core.extraction.local import LocalExtractor
from core.extraction.parsing import ParsedDocument
from core.extraction.prompting import (
    LOCAL_SYSTEM_PROMPT,
    build_messages,
    extract_json_text,
    target_json,
)
from core.extraction.schemas import ExtractedInvoice
from core.settings import Settings
from eval.generator.dataset import load_ground_truth


def answer(invoice: ExtractedInvoice) -> str:
    return target_json(invoice)


@pytest.fixture
def item(synthetic_dir: Path) -> tuple[ExtractionInput, ExtractedInvoice]:
    truth = load_ground_truth(synthetic_dir)[0]
    data = (synthetic_dir / truth.file).read_bytes()
    parsed = ParsedDocument("## FATURA\n| Café | 1 | 0,70 |", 1, "docling")
    return ExtractionInput(data, truth.sha256, truth.file, parsed), truth.extraction


def client(replies: list[Any], seen: list[dict[str, Any]], status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "body": json.loads(request.content)})
        return httpx.Response(status, json=replies.pop(0) if replies else {})

    return httpx.Client(base_url="http://llm.test", transport=httpx.MockTransport(handler))


def ollama_reply(content: str) -> dict[str, Any]:
    return {"message": {"content": content}, "prompt_eval_count": 900, "eval_count": 300}


def settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "llm_provider": "local",
        "llm_model": "qwen3:4b-instruct",
        "llm_input": "text",
    }
    return Settings(**{**base, **overrides})


def test_prompting_helpers() -> None:
    messages = build_messages("texto", include_schema=True, feedback="bad date")
    assert messages[0] == {"role": "system", "content": LOCAL_SYSTEM_PROMPT}
    assert "<document>\ntexto\n</document>" in messages[1]["content"]
    assert "JSON schema" in messages[1]["content"]
    assert "bad date" in messages[1]["content"]
    assert extract_json_text('<think>hm</think>\n```json\n{"a": 1}\n```') == '{"a": 1}'
    with pytest.raises(ValueError, match="no JSON"):
        extract_json_text("nothing here")


def test_target_json_is_compact_and_round_trips(
    item: tuple[ExtractionInput, ExtractedInvoice],
) -> None:
    _, truth = item
    text = target_json(truth)
    assert ": " not in text
    assert "null" not in text
    assert ExtractedInvoice.model_validate_json(text) == truth


def test_ollama_request(item: tuple[ExtractionInput, ExtractedInvoice]) -> None:
    extraction_input, truth = item
    seen: list[dict[str, Any]] = []
    extractor = LocalExtractor(settings(), client([ollama_reply(answer(truth))], seen))
    result = extractor.extract(extraction_input)
    [call] = seen
    assert call["path"] == "/api/chat"
    body = call["body"]
    assert body["model"] == "qwen3:4b-instruct"
    assert body["think"] is False
    assert body["format"]["title"] == "ExtractedInvoice"
    assert body["options"]["temperature"] == 0
    assert "images" not in body["messages"][-1]
    assert result.invoice == truth
    assert (result.input_tokens, result.output_tokens) == (900, 300)
    assert result.cost_usd == 0
    assert result.provider == "local"


def test_ollama_vision_sends_images(item: tuple[ExtractionInput, ExtractedInvoice]) -> None:
    extraction_input, truth = item
    seen: list[dict[str, Any]] = []
    LocalExtractor(
        settings(llm_input="text+image"), client([ollama_reply(answer(truth))], seen)
    ).extract(extraction_input)
    assert len(seen[0]["body"]["messages"][-1]["images"]) == 1


def test_openai_compatible_request(item: tuple[ExtractionInput, ExtractedInvoice]) -> None:
    extraction_input, truth = item
    seen: list[dict[str, Any]] = []
    reply = {
        "choices": [{"message": {"content": f"<think></think>{answer(truth)}"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    extractor = LocalExtractor(settings(local_llm_api="openai"), client([reply], seen))
    result = extractor.extract(extraction_input)
    assert seen[0]["path"] == "/v1/chat/completions"
    assert seen[0]["body"]["response_format"]["type"] == "json_schema"
    assert result.invoice == truth


def test_plain_mode_sends_short_prompt(item: tuple[ExtractionInput, ExtractedInvoice]) -> None:
    extraction_input, truth = item
    seen: list[dict[str, Any]] = []
    LocalExtractor(
        settings(local_llm_mode="plain"), client([ollama_reply(answer(truth))], seen)
    ).extract(extraction_input)
    body = seen[0]["body"]
    assert "format" not in body
    assert "JSON schema" not in body["messages"][-1]["content"]


def test_strict_schema_requires_every_key() -> None:
    from core.extraction.prompting import json_schema

    schema = json_schema()
    assert set(schema["required"]) == set(schema["properties"])
    line = schema["$defs"]["ExtractedLine"]
    assert set(line["required"]) == set(line["properties"])


def test_unconstrained_mode_puts_schema_in_prompt(
    item: tuple[ExtractionInput, ExtractedInvoice],
) -> None:
    extraction_input, truth = item
    seen: list[dict[str, Any]] = []
    LocalExtractor(
        settings(local_llm_mode="schema_prompt"), client([ollama_reply(answer(truth))], seen)
    ).extract(extraction_input)
    body = seen[0]["body"]
    assert "format" not in body
    assert "JSON schema" in body["messages"][-1]["content"]


def test_retries_invalid_json(item: tuple[ExtractionInput, ExtractedInvoice]) -> None:
    extraction_input, truth = item
    seen: list[dict[str, Any]] = []
    bad_date = truth.model_copy(update={"issue_date": "ontem"})
    replies = [
        ollama_reply("not json"),
        ollama_reply(answer(bad_date)),
        ollama_reply(answer(truth)),
    ]
    result = LocalExtractor(settings(llm_max_retries=2), client(replies, seen)).extract(
        extraction_input
    )
    assert result.attempts == 3
    assert "invalid" in seen[2]["body"]["messages"][-1]["content"]


def test_server_errors(item: tuple[ExtractionInput, ExtractedInvoice]) -> None:
    extraction_input, _ = item
    with pytest.raises(ExtractionError) as excinfo:
        LocalExtractor(settings(), client([{}], [], status=503)).extract(extraction_input)
    assert excinfo.value.retryable

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    unreachable = httpx.Client(base_url="http://llm.test", transport=httpx.MockTransport(down))
    with pytest.raises(ExtractionError, match="unreachable") as excinfo:
        LocalExtractor(settings(), unreachable).extract(extraction_input)
    assert excinfo.value.retryable


def test_no_text_no_images() -> None:
    empty = ExtractionInput(b"%PDF", "0" * 64, "x.pdf", None)
    with pytest.raises(ExtractionError, match="no document text"):
        LocalExtractor(settings(), client([], [])).extract(empty)


def test_factory_returns_local() -> None:
    assert get_extractor(settings()).name == "local"
