"""Document parsing: PDF/image → text (markdown) + positioned text boxes.

Docling is the primary parser (layout analysis, tables, OCR for scans). If it returns
too little text (e.g. a very poor scan) and PaddleOCR is installed, PaddleOCR is tried as
a fallback. Text boxes are kept (normalised, top-left origin) so the review UI can
highlight where a value was read.
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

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
    seconds: float | None = None  # time the parse took (kept in the cache for reporting)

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

    def __init__(
        self, ocr_model_size: Literal["tiny", "small", "medium"] = "tiny", fast_tables: bool = True
    ) -> None:
        """Defaults tuned on the synthetic set: RapidOCR on ONNX Runtime with the "tiny"
        models is ~3x faster on scans than the torch default with the same read rate,
        and the fast TableFormer mode costs little accuracy on invoice tables."""
        import importlib.util

        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            PdfPipelineOptions,
            RapidOcrOptions,
            TableFormerMode,
        )
        from docling.document_converter import (
            DocumentConverter,
            ImageFormatOption,
            PdfFormatOption,
        )

        options = PdfPipelineOptions(do_ocr=True, do_table_structure=True)
        if importlib.util.find_spec("onnxruntime") is not None:
            options.ocr_options = RapidOcrOptions(backend="onnxruntime", model_size=ocr_model_size)
        if fast_tables:
            setattr(options.table_structure_options, "mode", TableFormerMode.FAST)  # noqa: B010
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
        started = time.perf_counter()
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
            seconds=round(time.perf_counter() - started, 3),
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


# --------------------------------------------------------------------------- caching


class CachedParser:
    """Disk cache keyed by document hash: evaluation and fine-tuning re-read the same
    documents many times, and parsing (OCR) dominates their run time."""

    def __init__(self, factory: Callable[[], DocumentParser], cache_dir: Path) -> None:
        self._factory = factory
        self._parser: DocumentParser | None = None
        self.cache_dir = cache_dir
        self.name = "cached"

    def path_for(self, data: bytes) -> Path:
        return self.cache_dir / f"{hashlib.sha256(data).hexdigest()}.json"

    def get(self, data: bytes) -> ParsedDocument | None:
        path = self.path_for(data)
        if not path.exists():
            return None
        raw = json.loads(path.read_text())
        return ParsedDocument(
            markdown=raw["markdown"],
            page_count=raw["page_count"],
            parser=raw["parser"],
            boxes=[TextBox(**b) for b in raw.get("boxes", [])],
            seconds=raw.get("seconds"),
        )

    def put(self, data: bytes, parsed: ParsedDocument) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "markdown": parsed.markdown,
            "page_count": parsed.page_count,
            "parser": parsed.parser,
            "boxes": parsed.boxes_json(),
            "seconds": parsed.seconds,
        }
        tmp = self.path_for(data).with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False))
        tmp.replace(self.path_for(data))

    def parse(self, data: bytes, filename: str = "document") -> ParsedDocument:
        cached = self.get(data)
        if cached is not None:
            return cached
        if self._parser is None:
            self._parser = self._factory()
        parsed = self._parser.parse(data, filename)
        self.put(data, parsed)
        return parsed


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
