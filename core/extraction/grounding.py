"""Grounding: is a value the LLM reported actually printed in the document?

The cross-checks compare the extraction with the QR code and with its own arithmetic. A
model that *computes* a total instead of reading it (e.g. writes net + VAT when the
printed total is different) passes all of them, because its answer is consistent by
construction. Requiring the reported total to appear in the document text closes that
gap: the model may only report amounts that are printed.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# digits with optional thousands separators (".", ",", spaces) and an optional decimal part
_NUMBER = re.compile(r"\d[\d.,   ]*\d|\d")
_SPACES = re.compile(r"[   ]")


def _value(token: str) -> Decimal | None:
    """Read one numeric token the way a person would: the last "." or "," followed by one
    or two digits is the decimal mark; every other separator groups thousands."""
    token = _SPACES.sub("", token).strip(".,")
    if not token:
        return None
    last = max(token.rfind("."), token.rfind(","))
    if last != -1 and 1 <= len(token) - last - 1 <= 2:
        integer, decimals = token[:last], token[last + 1 :]
    else:
        integer, decimals = token, ""
    integer = integer.replace(".", "").replace(",", "")
    try:
        return Decimal(f"{integer or '0'}.{decimals or '0'}")
    except InvalidOperation:
        return None


def printed_amounts(text: str) -> set[Decimal]:
    """Every amount that can be read from ``text``. Runs of numbers separated by single
    spaces are read both as one number ("1 234,56") and as separate numbers ("2 12,50"),
    so a value is never missed because of how it was grouped."""
    amounts: set[Decimal] = set()
    for match in _NUMBER.finditer(text):
        run = match.group()
        pieces = [run, *_SPACES.split(run)]
        for piece in pieces:
            value = _value(piece)
            if value is not None:
                amounts.add(value.quantize(Decimal("0.01")))
    return amounts


def amount_is_printed(value: Decimal, text: str) -> bool:
    # signs are not read (credit notes may print "-12,30" or "12,30")
    return abs(value).quantize(Decimal("0.01")) in printed_amounts(text)
