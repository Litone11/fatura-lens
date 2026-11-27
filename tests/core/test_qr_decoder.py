import io
import sys

import numpy as np
import pytest
import segno
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from core.qr import decoder
from core.qr.decoder import decode_image, find_fiscal_qr
from tests.core.test_qr_parser import AT_EXAMPLE, MINIMAL


def qr_png(payload: str, scale: int = 4) -> Image.Image:
    buf = io.BytesIO()
    segno.make(payload, error="m", micro=False).save(buf, kind="png", scale=scale, border=4)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def on_page(qr: Image.Image, size: tuple[int, int] = (1654, 2339)) -> Image.Image:
    page = Image.new("RGB", size, "white")
    page.paste(qr, (120, size[1] - qr.height - 150))
    return page


def to_bytes(img: Image.Image, fmt: str = "PNG", **kwargs: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def scan_like(img: Image.Image, angle: float, sigma: float, seed: int = 0) -> Image.Image:
    rotated = img.rotate(angle, expand=True, fillcolor="white", resample=Image.Resampling.BICUBIC)
    arr = np.asarray(rotated.convert("L"), dtype=np.float32)
    arr += np.random.default_rng(seed).normal(0, sigma, arr.shape)
    noisy = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    return noisy.filter(ImageFilter.GaussianBlur(0.8))


def pdf_with_qr(payload: str) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(20 * mm, 270 * mm, "Fatura FT AB2019/0035")
    c.drawImage(ImageReader(qr_png(payload, scale=8)), 20 * mm, 20 * mm, 30 * mm, 30 * mm)
    c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture(params=["zbar", "opencv"])
def backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == "zbar":
        if decoder._pyzbar() is None:
            pytest.skip("zbar not installed")
    else:
        monkeypatch.setattr(decoder, "_pyzbar", lambda: None)
    return str(request.param)


def test_decode_clean_png(backend: str) -> None:
    assert decode_image(on_page(qr_png(AT_EXAMPLE))) == [AT_EXAMPLE]


def test_find_fiscal_qr_in_image_bytes(backend: str) -> None:
    assert find_fiscal_qr(to_bytes(on_page(qr_png(MINIMAL)))) == MINIMAL


@pytest.mark.parametrize(("angle", "sigma"), [(7, 15), (-12, 25), (90, 10), (180, 20)])
def test_decode_scan_like(backend: str, angle: float, sigma: float) -> None:
    img = scan_like(on_page(qr_png(AT_EXAMPLE)), angle, sigma)
    jpeg = to_bytes(img.convert("RGB"), "JPEG", quality=45)
    assert find_fiscal_qr(jpeg) == AT_EXAMPLE


def test_find_fiscal_qr_in_pdf(backend: str) -> None:
    assert find_fiscal_qr(pdf_with_qr(AT_EXAMPLE)) == AT_EXAMPLE


def test_ignores_non_fiscal_qr(backend: str) -> None:
    page = on_page(qr_png("https://example.com/promo"))
    assert find_fiscal_qr(to_bytes(page)) is None


def test_picks_fiscal_qr_among_several(backend: str) -> None:
    page = on_page(qr_png(MINIMAL))
    page.paste(qr_png("https://example.com/promo"), (900, 200))
    assert find_fiscal_qr(to_bytes(page)) == MINIMAL


def test_blank_page_returns_none() -> None:
    assert find_fiscal_qr(to_bytes(Image.new("RGB", (800, 1100), "white"))) is None


@pytest.mark.skipif(sys.platform != "darwin", reason="Homebrew path workaround is macOS-only")
def test_pyzbar_loads_on_macos_with_homebrew() -> None:
    from pathlib import Path

    if not any(Path(d, "libzbar.dylib").exists() for d in decoder._HOMEBREW_LIB_DIRS):
        pytest.skip("Homebrew zbar not installed")
    assert decoder._pyzbar() is not None
