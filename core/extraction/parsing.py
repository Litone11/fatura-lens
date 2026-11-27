"""Document parsing: PDF/image → text (markdown) + positioned text boxes.

Docling is the primary parser (layout analysis, tables, OCR for scans). If it returns
too little text (e.g. a very poor scan) and PaddleOCR is installed, PaddleOCR is tried as
a fallback. Text boxes are kept (normalised, top-left origin) so the review UI can
highlight where a value was read.
"""

from __future__ import annotations

import functools
import io
import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from core.documents import is_pdf, load_page_images, page_count

log = logging.getLogger(__name__)

MIN_CHARS_PER_PAGE = 80


@dataclass(frozen=True)
class TextBox:
    page: int  # 1-based
    text: str
    left: float  # all coordinates normalised to 0..1, origin at the top-left corner
    top: float
    right: float
    bottom: float


@dataclass
class ParsedDocument:
    markdown: str
    page_count: int
    parser: str
    boxes: list[TextBox] = field(default_factory=list)

    @property
    def chars_per_page(self) -> float:
        return len(self.markdown.strip()) / max(self.page_count, 1)

    def boxes_json(self) -> list[dict[str, Any]]:
        return [asdict(b) for b in self.boxes]


class DocumentParser(Protocol):
    name: str

    def parse(self, data: bytes, filename: str = "document") -> ParsedDocument: ...


class ParsingError(RuntimeError):
    pass


# --------------------------------------------------------------------------- Docling


class DoclingParser:
    name = "docling"

    def __init__(self, ocr_lang: tuple[str, ...] = ("pt", "en")) -> None:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import (
            DocumentConverter,
            ImageFormatOption,
            PdfFormatOption,
        )

        options = PdfPipelineOptions(do_ocr=True, do_table_structure=True)
        options.ocr_options.lang = list(ocr_lang)
        self._converter = DocumentConverter(
            allowed_formats=[InputFormat.PDF, InputFormat.IMAGE],
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=options),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
            },
        )

    def parse(self, data: bytes, filename: str = "document") -> ParsedDocument:
        from docling.datamodel.base_models import DocumentStream

        if "." not in filename:
            filename += ".pdf" if is_pdf(data) else ".png"
        try:
            result = self._converter.convert(DocumentStream(name=filename, stream=io.BytesIO(data)))
        except Exception as exc:  # docling raises a variety of exception types
            raise ParsingError(f"docling failed: {exc}") from exc
        doc = result.document
        return ParsedDocument(
            markdown=doc.export_to_markdown(),
            page_count=len(doc.pages) or page_count(data),
            parser=self.name,
            boxes=_docling_boxes(doc),
        )


def _docling_boxes(doc: Any) -> list[TextBox]:
    boxes: list[TextBox] = []

    def add(page_no: int, text: str, bbox: Any) -> None:
        page = doc.pages.get(page_no)
        if page is None or bbox is None or not text.strip():
            return
        width, height = page.size.width, page.size.height
        tl = bbox.to_top_left_origin(page_height=height)
        boxes.append(
            TextBox(
                page=page_no,
                text=text.strip(),
                left=round(tl.l / width, 5),
                top=round(tl.t / height, 5),
                right=round(tl.r / width, 5),
                bottom=round(tl.b / height, 5),
            )
        )

    for item, _level in doc.iterate_items():
        provs = getattr(item, "prov", None) or []
        table = getattr(item, "data", None)
        cells = getattr(table, "table_cells", None)
        if cells and provs:
            for cell in cells:
                add(provs[0].page_no, cell.text, cell.bbox)
            continue
        text = getattr(item, "text", "")
        for prov in provs:
            add(prov.page_no, text, prov.bbox)
    return boxes


# --------------------------------------------------------------------------- PaddleOCR


class PaddleOcrParser:
    """Plain OCR fallback for scans Docling cannot read (optional ``ocr`` dependency group)."""

    name = "paddleocr"

    def __init__(self) -> None:
        from paddleocr import PaddleOCR

        self._ocr = PaddleOCR(use_angle_cls=True, lang="pt", show_log=False)

    def parse(self, data: bytes, filename: str = "document") -> ParsedDocument:
        import numpy as np

        pages = load_page_images(data, dpi=250)
        lines: list[str] = []
        boxes: list[TextBox] = []
        for page_no, image in enumerate(pages, start=1):
            width, height = image.size
            result = self._ocr.ocr(np.asarray(image), cls=True) or []
            for entry in result[0] or []:
                points, (text, _score) = entry
                xs, ys = [p[0] for p in points], [p[1] for p in points]
                lines.append(text)
                boxes.append(
                    TextBox(
                        page_no,
                        text,
                        min(xs) / width,
                        min(ys) / height,
                        max(xs) / width,
                        max(ys) / height,
                    )
                )
            lines.append("")
        return ParsedDocument("\n".join(lines), len(pages), self.name, boxes)


# --------------------------------------------------------------------------- composition


class FallbackParser:
    """Try parsers in order; accept the first result with enough text."""

    name = "fallback"

    def __init__(self, parsers: list[DocumentParser]) -> None:
        if not parsers:
            raise ValueError("at least one parser is required")
        self.parsers = parsers

    def parse(self, data: bytes, filename: str = "document") -> ParsedDocument:
        best: ParsedDocument | None = None
        errors: list[str] = []
        for parser in self.parsers:
            try:
                parsed = parser.parse(data, filename)
            except ParsingError as exc:
                errors.append(str(exc))
                continue
            if parsed.chars_per_page >= MIN_CHARS_PER_PAGE:
                return parsed
            log.info(
                "%s returned little text (%.0f chars/page)", parser.name, parsed.chars_per_page
            )
            if best is None or len(parsed.markdown) > len(best.markdown):
                best = parsed
        if best is None:
            raise ParsingError("; ".join(errors) or "no parser produced output")
        return best


@functools.cache
def get_parser() -> DocumentParser:
    parsers: list[DocumentParser] = [DoclingParser()]
    try:
        parsers.append(PaddleOcrParser())
    except ImportError:
        log.info("PaddleOCR not installed; Docling is the only parser")
    return FallbackParser(parsers) if len(parsers) > 1 else parsers[0]
