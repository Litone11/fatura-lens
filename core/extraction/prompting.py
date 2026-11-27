"""Prompt format for local models. Training (fine-tuning) and inference must use exactly
the same messages, so both build them here."""

from __future__ import annotations

import json
import re
from functools import cache
from typing import Any

from core.extraction.schemas import ExtractedInvoice

LOCAL_SYSTEM_PROMPT = """\
Extract the data of a Portuguese invoice from its text and answer with one JSON object.
Report what is printed; never compute or correct values. Omit fields that are not printed.
Numbers: "1.234,56" -> 1234.56. Dates: YYYY-MM-DD. NIF: 9 digits, no "PT".
doc_type: FT Fatura, FS Fatura Simplificada, FR Fatura-Recibo, NC Nota de Crédito, \
ND Nota de Débito. doc_number exactly as printed (e.g. "FT 2026A/12").
lines: every item in order; line_total = printed line amount (after discount, before VAT); \
discount is an amount. vat_summary: one row per VAT rate (rate %, taxable base, VAT).
Consumidor final: omit buyer.name, buyer.nif as printed. Ignore QR codes."""

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


@cache
def schema_text() -> str:
    return json.dumps(ExtractedInvoice.model_json_schema(), separators=(",", ":"))


@cache
def json_schema() -> dict[str, Any]:
    """Schema for constrained decoding. Every key is required (nullable ones may be
    null): with optional keys, grammar-constrained small models stop early and skip
    most fields."""
    schema: dict[str, Any] = _all_required(ExtractedInvoice.model_json_schema())
    return schema


def _all_required(node: Any) -> Any:
    if isinstance(node, dict):
        node = {k: _all_required(v) for k, v in node.items()}
        if node.get("type") == "object" and "properties" in node:
            node["required"] = list(node["properties"])
            for prop in node["properties"].values():
                prop.pop("default", None)
        return node
    if isinstance(node, list):
        return [_all_required(v) for v in node]
    return node


def user_message(document_text: str, *, include_schema: bool = False) -> str:
    parts = [f"<document>\n{document_text.strip()}\n</document>"]
    if include_schema:
        parts.append(f"JSON schema:\n{schema_text()}")
    return "\n\n".join(parts)


def build_messages(
    document_text: str, *, include_schema: bool = False, feedback: str | None = None
) -> list[dict[str, str]]:
    content = user_message(document_text, include_schema=include_schema)
    if feedback:
        content += f"\n\nYour previous answer was invalid: {feedback}. Answer with valid JSON."
    return [
        {"role": "system", "content": LOCAL_SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]


def target_json(invoice: ExtractedInvoice) -> str:
    """Compact answer used as the fine-tuning target (fewer tokens = faster inference)."""
    return invoice.model_dump_json(exclude_none=True)


def extract_json_text(raw: str) -> str:
    """Strip reasoning blocks and markdown fences around a model's JSON answer."""
    text = _THINK.sub("", raw).strip()
    text = _FENCE.sub("", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise ValueError("no JSON object in the answer")
    return text[start : end + 1]
