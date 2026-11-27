"""Local LLM extraction (no API costs): Ollama or any OpenAI-compatible server.

The model reads the Docling text of the document (optionally page images, for vision
models served by Ollama). Output is constrained to the JSON schema when the server
supports it, then validated and normalised exactly like the cloud provider's output.
"""

from __future__ import annotations

import base64
import logging
import time
from typing import Any

import httpx
from pydantic import ValidationError

from core.extraction.llm import (
    ExtractionError,
    ExtractionInput,
    ExtractionResult,
    page_images_jpeg,
)
from core.extraction.normalize import NormalizationError, normalize
from core.extraction.prompting import build_messages, extract_json_text, json_schema
from core.extraction.schemas import ExtractedInvoice
from core.settings import Settings, get_settings

log = logging.getLogger(__name__)


class LocalExtractor:
    name = "local"

    def __init__(self, settings: Settings | None = None, client: httpx.Client | None = None):
        self.settings = settings or get_settings()
        self.client = client or httpx.Client(
            base_url=self.settings.local_llm_url.rstrip("/"),
            timeout=self.settings.local_llm_timeout,
        )

    # ---------------------------------------------------------------- requests

    def _ollama(self, messages: list[dict[str, Any]], images: list[str]) -> tuple[str, int, int]:
        if images:
            messages = [*messages[:-1], {**messages[-1], "images": images}]
        body: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": "30m",
            "options": {"temperature": 0, "num_ctx": self.settings.local_llm_num_ctx},
        }
        if self.settings.local_llm_mode == "constrained":
            body["format"] = json_schema()
        data = self._post("/api/chat", body)
        return (
            data.get("message", {}).get("content", ""),
            int(data.get("prompt_eval_count") or 0),
            int(data.get("eval_count") or 0),
        )

    def _openai(self, messages: list[dict[str, Any]]) -> tuple[str, int, int]:
        body: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self.settings.llm_max_tokens,
        }
        if self.settings.local_llm_mode == "constrained":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "invoice", "schema": json_schema()},
            }
        data = self._post("/v1/chat/completions", body)
        usage = data.get("usage") or {}
        return (
            data["choices"][0]["message"].get("content") or "",
            int(usage.get("prompt_tokens") or 0),
            int(usage.get("completion_tokens") or 0),
        )

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.client.post(path, json=body)
        except httpx.TransportError as exc:
            raise ExtractionError(f"local LLM unreachable: {exc}", retryable=True) from exc
        if response.status_code >= 500:
            raise ExtractionError(f"local LLM error {response.status_code}", retryable=True)
        if response.is_error:
            raise ExtractionError(f"local LLM rejected the request: {response.text[:300]}")
        result: dict[str, Any] = response.json()
        return result

    # ---------------------------------------------------------------- extraction

    def extract(self, item: ExtractionInput) -> ExtractionResult:
        settings = self.settings
        started = time.perf_counter()
        text = item.parsed.markdown if item.parsed else ""
        images: list[str] = []
        if settings.llm_input == "text+image" and settings.local_llm_api == "ollama":
            images = [
                base64.standard_b64encode(img).decode("ascii")
                for img in page_images_jpeg(item.data, settings.llm_max_pages)
            ]
        if not text and not images:
            raise ExtractionError("no document text to extract from (parsing failed)")

        feedback: str | None = None
        input_tokens = output_tokens = 0
        attempts = settings.llm_max_retries + 1
        for attempt in range(1, attempts + 1):
            messages = build_messages(
                text,
                include_schema=settings.local_llm_mode == "schema_prompt",
                feedback=feedback,
            )
            if settings.local_llm_api == "ollama":
                raw, n_in, n_out = self._ollama(list(messages), images)
            else:
                raw, n_in, n_out = self._openai(list(messages))
            input_tokens += n_in
            output_tokens += n_out
            try:
                invoice = ExtractedInvoice.model_validate_json(extract_json_text(raw))
                normalized = normalize(invoice)
            except (ValueError, ValidationError, NormalizationError) as exc:
                feedback = str(exc).splitlines()[0][:300]
                log.info("local extraction attempt %d invalid: %s", attempt, feedback)
                continue
            return ExtractionResult(
                invoice=invoice,
                normalized=normalized,
                provider=self.name,
                model=settings.llm_model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=int((time.perf_counter() - started) * 1000),
                attempts=attempt,
            )
        raise ExtractionError(f"no valid extraction after {attempts} attempts: {feedback}")
