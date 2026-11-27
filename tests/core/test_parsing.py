import random
from datetime import date

import pytest

from core.extraction.parsing import (
    DocumentParser,
    FallbackParser,
    ParsedDocument,
    ParsingError,
)
from core.vat import get_vat_table
from eval.generator.builder import InvoiceFactory
from eval.generator.render import LAYOUTS, fmt_money
from eval.generator.scan import to_scan


class StubParser:
    def __init__(self, name: str, text: str | None) -> None:
        self.name = name
        self.text = text
        self.calls = 0

    def parse(self, data: bytes, filename: str = "document") -> ParsedDocument:
        self.calls += 1
        if self.text is None:
            raise ParsingError(f"{self.name} broke")
        return ParsedDocument(self.text, 1, self.name)


def test_fallback_uses_first_good_result() -> None:
    first, second = StubParser("a", "x" * 200), StubParser("b", "y" * 500)
    assert FallbackParser([first, second]).parse(b"").parser == "a"
    assert second.calls == 0


def test_fallback_moves_on_when_text_is_poor() -> None:
    parsers: list[DocumentParser] = [StubParser("a", "tiny"), StubParser("b", "y" * 500)]
    assert FallbackParser(parsers).parse(b"").parser == "b"


def test_fallback_returns_best_poor_result() -> None:
    parsers: list[DocumentParser] = [StubParser("a", "tiny"), StubParser("b", "a bit more")]
    assert FallbackParser(parsers).parse(b"").parser == "b"


def test_fallback_skips_errors() -> None:
    parsers: list[DocumentParser] = [StubParser("a", None), StubParser("b", "y" * 500)]
    assert FallbackParser(parsers).parse(b"").parser == "b"


def test_fallback_raises_when_everything_fails() -> None:
    with pytest.raises(ParsingError, match="a broke"):
        FallbackParser([StubParser("a", None)]).parse(b"")


# --------------------------------------------------------------------------- docling


@pytest.fixture(scope="module")
def docling() -> DocumentParser:
    pytest.importorskip("docling")
    from core.extraction.parsing import DoclingParser

    return DoclingParser()


@pytest.mark.parsing
@pytest.mark.parametrize("variant", ["digital", "scan"])
def test_docling_reads_generated_invoice(docling: DocumentParser, variant: str) -> None:
    rng = random.Random(21)
    inv = InvoiceFactory(get_vat_table(), rng, n_suppliers=5, today=date(2026, 11, 27)).invoice()
    data = LAYOUTS["classic"](inv)
    filename = "invoice.pdf"
    if variant == "scan":
        data, ext = to_scan(data, rng, as_pdf=False)
        filename = f"invoice.{ext}"

    parsed = docling.parse(data, filename)

    assert parsed.page_count == 1
    assert inv.atcud in parsed.markdown
    assert fmt_money(inv.gross_total, symbol=False) in parsed.markdown
    assert parsed.boxes
    for box in parsed.boxes:
        assert 0 <= box.left < box.right <= 1.001
        assert 0 <= box.top < box.bottom <= 1.001
    total_boxes = [b for b in parsed.boxes if fmt_money(inv.gross_total, symbol=False) in b.text]
    assert total_boxes, "gross total should be locatable for UI highlighting"
