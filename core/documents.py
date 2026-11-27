"""Loading uploaded documents (PDF or image) as page images."""

from __future__ import annotations

import hashlib
import io
import threading

import pypdfium2 as pdfium
from PIL import Image, ImageOps

PDF_MAGIC = b"%PDF"
SUPPORTED_IMAGE_FORMATS = {"PNG", "JPEG", "TIFF", "BMP", "WEBP"}

# PDFium is not thread-safe: every call into pypdfium2 must hold this lock
# (FastAPI runs sync endpoints in a thread pool; the evaluation uses threads too).
PDFIUM_LOCK = threading.RLock()


class UnsupportedDocumentError(ValueError):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_pdf(data: bytes) -> bool:
    return data[:1024].lstrip().startswith(PDF_MAGIC)


def media_type(data: bytes) -> str:
    """Best-effort media type detection from the file contents."""
    if is_pdf(data):
        return "application/pdf"
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = (img.format or "").upper()
    except Exception as exc:
        raise UnsupportedDocumentError("not a PDF or a supported image") from exc
    if fmt not in SUPPORTED_IMAGE_FORMATS:
        raise UnsupportedDocumentError(f"unsupported image format {fmt!r}")
    return f"image/{fmt.lower()}"


def page_count(data: bytes) -> int:
    if is_pdf(data):
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(data)
            try:
                return len(pdf)
            finally:
                pdf.close()
    with Image.open(io.BytesIO(data)) as img:
        return getattr(img, "n_frames", 1)


def load_page_images(
    data: bytes, dpi: int = 200, max_pages: int | None = None
) -> list[Image.Image]:
    """Render every page of a PDF (or every frame of an image) to an RGB PIL image."""
    if is_pdf(data):
        return _render_pdf(data, dpi, max_pages)
    images: list[Image.Image] = []
    with Image.open(io.BytesIO(data)) as img:
        for frame in range(getattr(img, "n_frames", 1)):
            if max_pages is not None and frame >= max_pages:
                break
            img.seek(frame)
            images.append(ImageOps.exif_transpose(img).convert("RGB"))
    return images


def _render_pdf(data: bytes, dpi: int, max_pages: int | None) -> list[Image.Image]:
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(data)
        try:
            count = len(pdf) if max_pages is None else min(len(pdf), max_pages)
            images = []
            for index in range(count):
                page = pdf[index]
                try:
                    bitmap = page.render(scale=dpi / 72)
                    images.append(bitmap.to_pil().convert("RGB"))
                finally:
                    page.close()
            return images
        finally:
            pdf.close()
