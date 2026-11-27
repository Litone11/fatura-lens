"""Labels and formatting for the website: everything a person reads, in European Portuguese."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

LISBON = ZoneInfo("Europe/Lisbon")


@dataclass(frozen=True)
class StatusInfo:
    label: str
    short: str
    tone: str  # ok | warn | bad | wait | neutral
    icon: str


STATUSES: dict[str, StatusInfo] = {
    "pending": StatusInfo("Em espera", "Em espera", "wait", "clock"),
    "processing": StatusInfo("A processar", "A processar", "wait", "spinner"),
    "auto_approved": StatusInfo("Aprovada automaticamente", "Auto-aprovada", "ok", "check"),
    "needs_review": StatusInfo("Para rever", "Para rever", "warn", "alert"),
    "approved": StatusInfo("Aprovada", "Aprovada", "ok", "check"),
    "rejected": StatusInfo("Rejeitada", "Rejeitada", "neutral", "x"),
    "failed": StatusInfo("Erro no processamento", "Erro", "bad", "x"),
    "duplicate": StatusInfo("Possível duplicado", "Duplicado?", "warn", "copy"),
}
FINAL_STATUSES = {"auto_approved", "needs_review", "approved", "rejected", "failed", "duplicate"}


def status_info(status: Any) -> StatusInfo:
    key = str(getattr(status, "value", status))
    return STATUSES.get(key, StatusInfo(key, key, "neutral", "clock"))


FIELDS = {
    "supplier_nif": "NIF do fornecedor",
    "supplier_name": "Fornecedor",
    "buyer_nif": "NIF do cliente",
    "doc_type": "Tipo de documento",
    "doc_number": "Número",
    "atcud": "ATCUD",
    "issue_date": "Data",
    "due_date": "Vencimento",
    "net_total": "Total sem IVA",
    "tax_total": "IVA",
    "gross_total": "Total",
}

DOC_TYPES = {
    "FT": "Fatura",
    "FS": "Fatura simplificada",
    "FR": "Fatura-recibo",
    "ND": "Nota de débito",
    "NC": "Nota de crédito",
}

REGIONS = {"PT": "Continente", "PT-AC": "Açores", "PT-MA": "Madeira", "0": "Fora de Portugal"}
RATE_TYPES = {
    "normal": "normal",
    "intermediate": "intermédia",
    "reduced": "reduzida",
    "exempt": "isento",
}

# check name -> (short title, plain explanation)
CHECKS: dict[str, tuple[str, str]] = {
    "qr.present": (
        "Sem QR code",
        "Não foi encontrado o QR code fiscal, por isso não há como confirmar os valores "
        "automaticamente.",
    ),
    "qr.parsable": (
        "QR code ilegível",
        "O QR code foi lido, mas o conteúdo não segue o formato definido pela AT.",
    ),
    "qr.document_status": (
        "Documento anulado",
        "O QR code indica que este documento foi anulado por quem o emitiu.",
    ),
    "qr.issuer_nif_valid": (
        "NIF do fornecedor inválido no QR code",
        "O NIF do fornecedor no QR code não passa o dígito de controlo.",
    ),
    "qr.buyer_nif_valid": (
        "NIF do cliente inválido no QR code",
        "O NIF do cliente no QR code não passa o dígito de controlo.",
    ),
    "qr.taxes_consistent": (
        "Impostos do QR code não somam",
        "O total de impostos no QR code é diferente da soma do IVA e do imposto do selo.",
    ),
    "qr.total_consistent": (
        "Total do QR code não soma",
        "O total no QR code é diferente da soma das bases, dos valores isentos e dos impostos.",
    ),
    "date.not_future": ("Data no futuro", "A data da fatura é posterior a hoje."),
    "extract.available": (
        "Não foi possível ler a fatura",
        "A leitura automática do documento falhou.",
    ),
    "extract.required_fields": (
        "Faltam dados",
        "A leitura não encontrou todos os campos obrigatórios.",
    ),
    "extract.supplier_nif_valid": (
        "NIF do fornecedor inválido",
        "O NIF lido na fatura não passa o dígito de controlo.",
    ),
    "extract.gross_total_in_document": (
        "O total não aparece na fatura",
        "O total lido não está impresso em nenhum sítio do documento.",
    ),
    "cross.issuer_nif": (
        "NIF do fornecedor não confere",
        "O NIF lido na fatura é diferente do NIF no QR code.",
    ),
    "cross.buyer_nif": (
        "NIF do cliente não confere",
        "O NIF do cliente lido na fatura é diferente do que está no QR code.",
    ),
    "cross.issue_date": ("Data não confere", "A data lida é diferente da data no QR code."),
    "cross.doc_number": (
        "Número não confere",
        "O número do documento lido é diferente do número no QR code.",
    ),
    "cross.doc_type": (
        "Tipo de documento não confere",
        "O tipo lido (fatura, nota de crédito, …) é diferente do que está no QR code.",
    ),
    "cross.atcud": ("ATCUD não confere", "O ATCUD lido é diferente do que está no QR code."),
    "cross.gross_total": (
        "Total não confere",
        "O total lido na fatura é diferente do total no QR code.",
    ),
    "cross.tax_total": ("IVA não confere", "O IVA lido é diferente do valor no QR code."),
    "cross.net_total": (
        "Total sem IVA não confere",
        "O total sem IVA lido é diferente do que resulta do QR code.",
    ),
    "cross.vat_summary": (
        "Resumo do IVA não confere",
        "As bases e o IVA de cada taxa não coincidem com o QR code.",
    ),
    "cross.lines_by_rate": (
        "Linhas não batem com o QR code",
        "A soma das linhas de cada taxa de IVA é diferente das bases no QR code.",
    ),
    "arith.line_amount": (
        "Linha que não soma",
        "Quantidade × preço − desconto é diferente do total da linha.",
    ),
    "qr.vat_rate": (
        "IVA do QR code não corresponde à taxa",
        "O IVA no QR code não corresponde à taxa em vigor na região.",
    ),
    "arith.lines_sum_net": (
        "Soma das linhas errada",
        "A soma das linhas é diferente do total sem IVA.",
    ),
    "arith.net_plus_tax": (
        "Total não soma",
        "O total sem IVA mais o IVA é diferente do total da fatura.",
    ),
    "arith.vat_summary_sum": (
        "Resumo do IVA não soma",
        "O IVA de cada taxa não soma o total de IVA.",
    ),
    "vat.line_rates_allowed": (
        "Taxa de IVA que não existe na região",
        "Há linhas com uma taxa de IVA que não se aplica na região fiscal da fatura.",
    ),
    "duplicate.exact": (
        "Fatura repetida",
        "Já existe uma fatura com o mesmo fornecedor e o mesmo ATCUD, ou o mesmo ficheiro.",
    ),
    "duplicate.fuzzy": (
        "Possível duplicado",
        "Existe uma fatura muito parecida: mesmo fornecedor, mesmo total e datas próximas.",
    ),
    "anomaly.unknown_supplier": ("Fornecedor novo", "É a primeira fatura deste fornecedor."),
    "anomaly.amount_outlier": (
        "Valor fora do habitual",
        "O total está muito acima ou muito abaixo do que este fornecedor costuma faturar.",
    ),
}

# check name -> how it reads when it passed (the titles above describe a failure)
PASSED: dict[str, str] = {
    "qr.present": "QR code fiscal encontrado",
    "qr.parsable": "QR code no formato da AT",
    "qr.document_status": "Documento não anulado",
    "qr.issuer_nif_valid": "NIF do fornecedor válido no QR code",
    "qr.buyer_nif_valid": "NIF do cliente válido no QR code",
    "qr.taxes_consistent": "Impostos do QR code somam certo",
    "qr.total_consistent": "Total do QR code soma certo",
    "qr.vat_rate": "IVA do QR code de acordo com a taxa",
    "date.not_future": "Data não está no futuro",
    "extract.available": "Fatura lida",
    "extract.required_fields": "Campos obrigatórios todos lidos",
    "extract.supplier_nif_valid": "NIF do fornecedor válido",
    "extract.gross_total_in_document": "Total impresso na fatura",
    "cross.issuer_nif": "NIF do fornecedor confere",
    "cross.buyer_nif": "NIF do cliente confere",
    "cross.issue_date": "Data confere",
    "cross.doc_number": "Número confere",
    "cross.doc_type": "Tipo de documento confere",
    "cross.atcud": "ATCUD confere",
    "cross.gross_total": "Total confere",
    "cross.tax_total": "IVA confere",
    "cross.net_total": "Total sem IVA confere",
    "cross.vat_summary": "Resumo do IVA confere",
    "cross.lines_by_rate": "Linhas batem com o QR code",
    "arith.line_amount": "Linha soma certo",
    "arith.lines_sum_net": "Soma das linhas certa",
    "arith.net_plus_tax": "Total sem IVA mais IVA dá o total",
    "arith.vat_summary_sum": "Resumo do IVA soma certo",
    "vat.line_rates_allowed": "Taxas de IVA válidas na região",
    "duplicate.exact": "Não é repetida",
    "duplicate.fuzzy": "Sem faturas parecidas",
    "anomaly.unknown_supplier": "Fornecedor já conhecido",
    "anomaly.amount_outlier": "Valor dentro do habitual",
}

_LINE_CHECK = re.compile(r"arith\.line_amount\[(\d+)\]")
_VAT_RATE_CHECK = re.compile(r"qr\.vat_rate\.([A-Z0-9-]+)(?:\.(\w+))?")


def check_text(name: str, fallback: str | None = None) -> tuple[str, str]:
    """(title, explanation) for a validation check name."""
    if name in CHECKS:
        return CHECKS[name]
    if m := _LINE_CHECK.fullmatch(name):
        return (
            f"Linha {int(m.group(1)) + 1} não soma",
            "Quantidade × preço − desconto é diferente do total da linha.",
        )
    if m := _VAT_RATE_CHECK.fullmatch(name):
        region = REGIONS.get(m.group(1), m.group(1))
        rate = RATE_TYPES.get(m.group(2) or "", m.group(2) or "")
        what = f"à taxa {rate} " if rate else "às taxas "
        return (
            "IVA do QR code não corresponde à taxa",
            f"O IVA no QR code não corresponde {what}em vigor ({region}).",
        )
    return name, fallback or ""


def check_title(name: str) -> str:
    return check_text(name)[0]


def passed_title(name: str) -> str:
    """How a check reads when it passed: "Data confere", "Linha 2 soma certo"."""
    if name in PASSED:
        return PASSED[name]
    if m := _LINE_CHECK.fullmatch(name):
        return f"Linha {int(m.group(1)) + 1} soma certo"
    if _VAT_RATE_CHECK.fullmatch(name):
        return PASSED["qr.vat_rate"]
    return name


# ------------------------------------------------------------------ numbers and dates


def _group(integer: str, sep: str = ".") -> str:
    groups: list[str] = []
    while integer:
        groups.insert(0, integer[-3:])
        integer = integer[:-3]
    return sep.join(groups) or "0"


def number(value: Any, places: int | None = 2) -> str:
    """1234.5 -> "1.234,50" (places=None keeps the significant decimals: 2.5000 -> "2,5")."""
    if value is None or value == "":
        return "—"
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    if places is None:
        text = format(amount.normalize(), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
    else:
        text = f"{amount:.{places}f}"
    sign = "-" if text.startswith("-") else ""
    integer, _, decimals = text.lstrip("-").partition(".")
    return f"{sign}{_group(integer)}{',' + decimals if decimals else ''}"


def eur(value: Any) -> str:
    text = number(value)
    return text if text == "—" else f"{text} €"


def percent(value: Any) -> str:
    text = number(value, None)
    return text if text == "—" else f"{text}%"


def _as_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(LISBON).date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def pt_date(value: Any) -> str:
    day = _as_date(value)
    return "—" if day is None else day.strftime("%d/%m/%Y")


def _local(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(LISBON)


def pt_datetime(value: datetime | None) -> str:
    return "—" if value is None else _local(value).strftime("%d/%m/%Y, %H:%M")


def ago(value: datetime | None, now: datetime | None = None) -> str:
    if value is None:
        return "—"
    seconds = ((now or datetime.now(UTC)) - _local(value)).total_seconds()
    if seconds < 60:
        return "agora mesmo"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"há {minutes} min"
    hours = minutes // 60
    if hours < 24:
        return f"há {hours} h"
    days = hours // 24
    if days == 1:
        return "ontem"
    if days < 30:
        return f"há {days} dias"
    return pt_date(value)


def price(value: Any) -> str:
    """Unit prices keep their significant decimals, with at least two: 2.5 -> "2,50"."""
    if value is None or value == "":
        return "—"
    try:
        amount = Decimal(str(value)).normalize()
    except InvalidOperation:
        return str(value)
    exponent = amount.as_tuple().exponent
    places = max(2, -exponent if isinstance(exponent, int) else 2)
    return number(amount, places)


def seconds(ms: int | None) -> str:
    return "—" if ms is None else f"{number(Decimal(ms) / 1000, 1)} s"


_NUMERIC = re.compile(r"-?\d+\.\d{2}")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def plain_value(value: Any) -> str:
    """A raw check value ("1234.50", "2026-03-10", "PT") as a person would write it."""
    if value is None or value == "":
        return "—"
    text = str(value)
    if _NUMERIC.fullmatch(text):
        return number(text)
    if _ISO_DATE.fullmatch(text):
        return pt_date(text)
    return text


# ------------------------------------------------------------------ form input


def money_input(value: Any) -> str:
    """Prefill for an amount field: 1234.5 -> "1234,50" (no thousands separator)."""
    if value is None or value == "":
        return ""
    try:
        return f"{Decimal(str(value)):.2f}".replace(".", ",")
    except InvalidOperation:
        return str(value)


def parse_money(text: str | None) -> str | None:
    """What a person typed ("1.234,56", "1234,56 €", "1234.56") -> "1234.56"."""
    if text is None:
        return None
    cleaned = re.sub(r"[\s €]", "", text)
    if not cleaned:
        return None
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif cleaned.count(".") > 1 or ("." in cleaned and len(cleaned.rsplit(".", 1)[1]) == 3):
        cleaned = cleaned.replace(".", "")
    try:
        return f"{Decimal(cleaned):.2f}"
    except InvalidOperation as exc:
        raise ValueError(f"«{text}» não é um valor válido") from exc


FILTERS = {
    "eur": eur,
    "number": number,
    "price": price,
    "percent": percent,
    "pt_date": pt_date,
    "pt_datetime": pt_datetime,
    "ago": ago,
    "seconds": seconds,
    "plain": plain_value,
    "money_input": money_input,
    "check_title": check_title,
    "passed_title": passed_title,
}
