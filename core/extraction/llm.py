"""Provider-agnostic LLM extraction layer.

``Extractor.extract()`` turns a document (raw bytes + Docling output) into an
:class:`ExtractedInvoice` and reports tokens, cost and latency. Implementations:

* :class:`AnthropicExtractor` - Claude with structured outputs (Pydantic schema).
* :class:`FakeExtractor` - offline; returns the synthetic ground truth (optionally
  perturbed) so the rest of the pipeline and the evaluation run without API costs.

The QR code values are intentionally **never** given to the model: the two sources
must stay independent for the cross-validation to mean anything.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import io
import json
import logging
import random
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import BaseModel, ValidationError

from core.documents import load_page_images
from core.extraction.normalize import NormalizationError, NormalizedInvoice, normalize
from core.extraction.parsing import ParsedDocument
from core.extraction.schemas import ExtractedInvoice
from core.settings import Settings, get_settings

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass(frozen=True)
class ExtractionInput:
    data: bytes
    sha256: str
    filename: str
    parsed: ParsedDocument | None


@dataclass
class ExtractionResult:
    invoice: ExtractedInvoice
    normalized: NormalizedInvoice
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    latency_ms: int = 0
    attempts: int = 1


class ExtractionError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class Extractor(Protocol):
    name: str

    def extract(self, item: ExtractionInput) -> ExtractionResult: ...


# --------------------------------------------------------------------------- pricing


class ModelPrice(BaseModel):
    input: Decimal
    output: Decimal
    cache_write: Decimal
    cache_read: Decimal


@functools.cache
def load_pricing(path: Path) -> dict[str, ModelPrice]:
    raw = yaml.safe_load(path.read_text())
    return {model: ModelPrice(**values) for model, values in raw.items()}


def compute_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    pricing_path: Path | None = None,
) -> Decimal:
    prices = load_pricing(pricing_path or get_settings().llm_pricing_config)
    price = prices.get(model)
    if price is None:
        log.warning("no pricing for model %s; cost recorded as 0", model)
        return Decimal(0)
    million = Decimal(1_000_000)
    total = (
        price.input * input_tokens
        + price.output * output_tokens
        + price.cache_read * cache_read_tokens
        + price.cache_write * cache_write_tokens
    ) / million
    return total.quantize(Decimal("0.000001"))


# --------------------------------------------------------------------------- Anthropic

SYSTEM_PROMPT = """\
You extract data from Portuguese invoices (faturas, faturas simplificadas, faturas-recibo, \
notas de crédito/débito) for bookkeeping software.

Report what is PRINTED on the document. Do not compute, infer or correct values:
- If a field is not printed, return null (or an empty list).
- If printed numbers are inconsistent (e.g. line totals that do not add up), report them \
exactly as printed. Downstream checks rely on this.

Formatting rules:
- Portuguese numbers use a decimal comma and dot or space thousands separators: \
"1.234,56 €" → 1234.56. Output plain numbers without currency symbols.
- NIF/NIPC: digits only, without a "PT" prefix or spaces.
- Dates: output YYYY-MM-DD (documents usually print DD-MM-YYYY or DD/MM/YYYY).
- doc_type: FT = Fatura, FS = Fatura Simplificada, FR = Fatura-Recibo, NC = Nota de Crédito, \
ND = Nota de Débito.
- doc_number: exactly as printed, including the type prefix and series (e.g. "FT 2026A/123").
- lines: one entry per printed item, in document order. line_total is the printed line \
amount (after discount, before VAT). discount is an amount, not a percentage.
- vat_summary: one row per VAT rate from the VAT summary (taxa / incidência / IVA).
- If the customer is "Consumidor final", set buyer.name to null and buyer.nif to the printed \
NIF (often 999999990).
- Ignore QR codes and barcodes.

You may receive both the page images and text produced by OCR/layout analysis. Prefer the \
text for exact characters, but when it is garbled or disagrees with the image, trust the image.\
"""


def _image_block(jpeg: bytes) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(jpeg).decode("ascii"),
        },
    }


def page_images_jpeg(data: bytes, max_pages: int, max_side: int = 1568) -> list[bytes]:
    images = []
    for page in load_page_images(data, dpi=150, max_pages=max_pages):
        page.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        page.save(buf, format="JPEG", quality=88)
        images.append(buf.getvalue())
    return images


class AnthropicExtractor:
    name = "anthropic"

    def __init__(self, settings: Settings | None = None, client: Any | None = None) -> None:
        self.settings = settings or get_settings()
        if client is None:
            import anthropic

            key = self.settings.anthropic_api_key
            client = anthropic.Anthropic(api_key=key.get_secret_value() if key else None)
        self.client: Any = client

    def _content(self, item: ExtractionInput, feedback: str | None) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = []
        if self.settings.llm_input == "text+image" or item.parsed is None:
            content += [
                _image_block(img)
                for img in page_images_jpeg(item.data, self.settings.llm_max_pages)
            ]
        if item.parsed is not None:
            content.append(
                {
                    "type": "text",
                    "text": "Text extracted from the document by layout analysis/OCR:\n"
                    f"<document>\n{item.parsed.markdown}\n</document>",
                }
            )
        instruction = "Extract the invoice data."
        if feedback:
            instruction += (
                f"\n\nA previous attempt produced invalid output: {feedback}\n"
                "Fix that problem in this answer."
            )
        content.append({"type": "text", "text": instruction})
        return content

    def _call(self, item: ExtractionInput, feedback: str | None) -> Any:
        import anthropic

        try:
            return self.client.beta.messages.parse(
                model=self.settings.llm_model,
                max_tokens=self.settings.llm_max_tokens,
                system=[
                    {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
                ],
                messages=[{"role": "user", "content": self._content(item, feedback)}],
                output_format=ExtractedInvoice,
                output_config={"effort": self.settings.llm_effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except (anthropic.RateLimitError, anthropic.InternalServerError) as exc:
            raise ExtractionError(f"LLM temporarily unavailable: {exc}", retryable=True) from exc
        except anthropic.APIConnectionError as exc:
            raise ExtractionError(f"LLM connection error: {exc}", retryable=True) from exc
        except anthropic.APIStatusError as exc:
            raise ExtractionError(f"LLM request failed ({exc.status_code}): {exc}") from exc

    def extract(self, item: ExtractionInput) -> ExtractionResult:
        started = time.perf_counter()
        totals = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        cost = Decimal(0)
        feedback: str | None = None
        model = self.settings.llm_model
        attempts = self.settings.llm_max_retries + 1

        for attempt in range(1, attempts + 1):
            response = self._call(item, feedback)
            model = getattr(response, "model", None) or model
            usage = response.usage
            usage_counts = {
                "input": usage.input_tokens or 0,
                "output": usage.output_tokens or 0,
                "cache_read": getattr(usage, "cache_read_input_tokens", 0) or 0,
                "cache_write": getattr(usage, "cache_creation_input_tokens", 0) or 0,
            }
            for key, value in usage_counts.items():
                totals[key] += value
            cost += compute_cost(
                model,
                usage_counts["input"],
                usage_counts["output"],
                usage_counts["cache_read"],
                usage_counts["cache_write"],
            )

            if response.stop_reason == "refusal":
                raise ExtractionError("the model declined to process this document")
            if response.stop_reason == "max_tokens":
                feedback = "the answer was cut off (max_tokens); keep descriptions concise"
                continue
            parsed = response.parsed_output
            if parsed is None:
                feedback = "no structured output was returned"
                continue
            try:
                invoice = (
                    parsed
                    if isinstance(parsed, ExtractedInvoice)
                    else ExtractedInvoice.model_validate(parsed)
                )
                normalized = normalize(invoice)
            except (ValidationError, NormalizationError) as exc:
                feedback = str(exc)
                log.info("extraction attempt %d invalid: %s", attempt, feedback)
                continue
            return ExtractionResult(
                invoice=invoice,
                normalized=normalized,
                provider=self.name,
                model=model,
                input_tokens=totals["input"],
                output_tokens=totals["output"],
                cache_read_tokens=totals["cache_read"],
                cache_write_tokens=totals["cache_write"],
                cost_usd=cost,
                latency_ms=int((time.perf_counter() - started) * 1000),
                attempts=attempt,
            )
        raise ExtractionError(f"no valid extraction after {attempts} attempts: {feedback}")


# --------------------------------------------------------------------------- fake


class FakeExtractor:
    """Returns the synthetic ground truth for a document (matched by SHA-256).

    With ``error_rate > 0`` it deterministically corrupts one field of some documents,
    simulating LLM mistakes so the validation engine can be measured against them.
    """

    name = "fake"

    def __init__(self, ground_truth_dir: Path, error_rate: float = 0.0) -> None:
        self.ground_truth_dir = ground_truth_dir
        self.error_rate = error_rate
        self._index: dict[str, dict[str, Any]] | None = None

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._index is None:
            index = {}
            for path in self.ground_truth_dir.glob("*.json"):
                try:
                    doc = json.loads(path.read_text())
                except json.JSONDecodeError:
                    continue
                if isinstance(doc, dict) and "sha256" in doc and "extraction" in doc:
                    index[doc["sha256"]] = doc["extraction"]
            self._index = index
        return self._index

    def extract(self, item: ExtractionInput) -> ExtractionResult:
        started = time.perf_counter()
        raw = self._load().get(item.sha256)
        if raw is None:
            raise ExtractionError(f"no ground truth for document {item.sha256[:12]}")
        invoice = ExtractedInvoice.model_validate(raw)
        seed = int(hashlib.sha256(item.sha256.encode()).hexdigest()[:8], 16)
        rng = random.Random(seed)
        if rng.random() < self.error_rate:
            invoice = perturb(invoice, rng)
        return ExtractionResult(
            invoice=invoice,
            normalized=normalize(invoice),
            provider=self.name,
            model="fake",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def perturb(invoice: ExtractedInvoice, rng: random.Random) -> ExtractedInvoice:
    """Introduce one realistic reading mistake."""
    data = invoice.model_dump()
    kind = rng.choice(["gross_total", "supplier_nif", "line_total", "issue_date", "tax_total"])
    if kind in ("gross_total", "tax_total") and data[kind] is not None:
        data[kind] = round(data[kind] + rng.choice([-1, 1]) * rng.choice([0.1, 1, 10]), 2)
    elif kind == "supplier_nif" and data["supplier"]["nif"]:
        nif = data["supplier"]["nif"]
        pos = rng.randrange(len(nif))
        data["supplier"]["nif"] = nif[:pos] + str((int(nif[pos]) + 1) % 10) + nif[pos + 1 :]
    elif kind == "line_total" and data["lines"]:
        line = rng.choice(data["lines"])
        if line["line_total"] is not None:
            line["line_total"] = round(line["line_total"] * rng.choice([0.1, 10]), 2)
    elif kind == "issue_date" and data["issue_date"]:
        y, m, d = data["issue_date"].split("-")
        data["issue_date"] = f"{y}-{d}-{m}" if int(d) <= 12 and d != m else f"{int(y) - 1}-{m}-{d}"
    return ExtractedInvoice.model_validate(data)


def get_extractor(settings: Settings | None = None) -> Extractor:
    settings = settings or get_settings()
    if settings.llm_provider == "fake":
        return FakeExtractor(settings.fake_ground_truth_dir, settings.fake_error_rate)
    if settings.llm_provider == "local":
        from core.extraction.local import LocalExtractor

        return LocalExtractor(settings)
    return AnthropicExtractor(settings)
