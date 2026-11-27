"""Shared UI bits: API client, labels, formatting."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import streamlit as st

from ui.client import ApiClient

STATUS_LABELS = {
    "pending": "Pendente",
    "processing": "Em processamento",
    "auto_approved": "Auto-aprovada",
    "needs_review": "Para revisão",
    "approved": "Aprovada",
    "rejected": "Rejeitada",
    "failed": "Falhou",
    "duplicate": "Duplicada",
}
STATUS_ICONS = {
    "pending": "⏳",
    "processing": "⚙️",
    "auto_approved": "✅",
    "needs_review": "🔎",
    "approved": "✔️",
    "rejected": "⛔",
    "failed": "❗",
    "duplicate": "♊",
}


@st.cache_resource
def client() -> ApiClient:
    return ApiClient()


def status_label(status: str) -> str:
    return f"{STATUS_ICONS.get(status, '')} {STATUS_LABELS.get(status, status)}"


def eur(value: Any) -> str:
    if value is None:
        return "—"
    amount = Decimal(str(value))
    integer, _, cents = f"{abs(amount):.2f}".partition(".")
    groups: list[str] = []
    while integer:
        groups.insert(0, integer[-3:])
        integer = integer[:-3]
    sign = "-" if amount < 0 else ""
    return f"{sign}{'.'.join(groups)},{cents} €"


def invoice_label(item: dict[str, Any]) -> str:
    supplier = item.get("supplier_name") or item.get("supplier_nif") or "?"
    number = item.get("doc_number") or item.get("original_filename") or ""
    return f"#{item['id']} · {supplier} · {number} · {eur(item.get('gross_total'))}"
