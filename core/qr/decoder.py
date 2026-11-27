"""Find and decode the fiscal QR code in a PDF or image.

Strategy: render pages, try ``pyzbar`` (zbar) first and OpenCV as a fallback, on the
original image and on a few pre-processed variants that help with scans (upscaling,
binarisation, denoising). The first payload that looks like a fiscal QR wins.
"""

from __future__ import annotations

import functools
import logging
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import cast

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from core.documents import is_pdf, load_page_images
from core.qr.parser import looks_like_fiscal_qr

log = logging.getLogger(__name__)

GrayImage = NDArray[np.uint8]

_HOMEBREW_LIB_DIRS = ("/opt/homebrew/lib", "/usr/local/lib")


@functools.cache
def _pyzbar() -> ModuleType | None:
    """Import pyzbar, helping it find Homebrew's libzbar on macOS. ``None`` if unavailable."""
    try:
        from pyzbar import pyzbar

        return cast(ModuleType, pyzbar)
    except ImportError:
        pass
    if sys.platform == "darwin":
        extra = [d for d in _HOMEBREW_LIB_DIRS if Path(d, "libzbar.dylib").exists()]
        if extra:
            current = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
            os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = os.pathsep.join(
                [*extra, *filter(None, current.split(os.pathsep))]
            )
            try:
                from pyzbar import pyzbar

                return cast(ModuleType, pyzbar)
            except ImportError:
                pass
    log.warning("zbar not available; falling back to OpenCV QR detection only")
    return None


def _to_text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _decode_zbar(gray: GrayImage) -> list[str]:
    pyzbar = _pyzbar()
    if pyzbar is None:
        return []
    symbols = pyzbar.decode(gray, symbols=[pyzbar.ZBarSymbol.QRCODE])
    return [_to_text(s.data) for s in symbols]


@functools.cache
def _opencv_detectors() -> tuple[cv2.QRCodeDetector, cv2.QRCodeDetectorAruco]:
    return cv2.QRCodeDetector(), cv2.QRCodeDetectorAruco()


def _decode_opencv(gray: GrayImage) -> list[str]:
    payloads: list[str] = []
    for detector in _opencv_detectors():
        try:
            ok, decoded, _points, _ = detector.detectAndDecodeMulti(gray)
        except cv2.error:
            continue
        if ok:
            payloads.extend(p for p in decoded if p)
        if payloads:
            break
    return payloads


def _u8(image: object) -> GrayImage:
    return np.asarray(image, dtype=np.uint8)


def _variants(gray: GrayImage) -> Iterator[GrayImage]:
    yield gray
    height, width = gray.shape
    if max(height, width) < 2500:
        yield _u8(cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    yield _u8(otsu)
    denoised = _u8(cv2.medianBlur(gray, 3))
    _, otsu_denoised = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    yield _u8(otsu_denoised)
    yield _u8(
        cv2.adaptiveThreshold(
            denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 51, 10
        )
    )


def _to_gray(image: Image.Image | NDArray[np.uint8]) -> GrayImage:
    if isinstance(image, Image.Image):
        return np.asarray(image.convert("L"), dtype=np.uint8)
    if image.ndim == 3:
        return cv2.cvtColor(image, cv2.COLOR_RGB2GRAY).astype(np.uint8)
    return image.astype(np.uint8)


def decode_image(image: Image.Image | NDArray[np.uint8]) -> list[str]:
    """All QR payloads found in one image (tries several pre-processing variants)."""
    gray = _to_gray(image)
    for variant in _variants(gray):
        payloads = _decode_zbar(variant) or _decode_opencv(variant)
        if payloads:
            return list(dict.fromkeys(payloads))  # dedupe, keep order
    return []


def find_fiscal_qr(data: bytes, max_pages: int = 5) -> str | None:
    """Return the fiscal QR payload found in a PDF/image document, or ``None``.

    Pages are tried at 200 dpi first and again at 300 dpi if nothing is found.
    """
    for dpi in (200, 300) if is_pdf(data) else (200,):
        for page in load_page_images(data, dpi=dpi, max_pages=max_pages):
            for payload in decode_image(page):
                if looks_like_fiscal_qr(payload):
                    return payload.strip()
    return None
