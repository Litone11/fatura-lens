"""Turn a rendered PDF into a "scanned" document: rotation, noise, blur, JPEG artefacts."""

from __future__ import annotations

import io
import random

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

from core.documents import load_page_images


def degrade(page: Image.Image, rng: random.Random, strength: float = 1.0) -> Image.Image:
    angle = rng.uniform(-2.5, 2.5) * strength
    img = page.convert("L").rotate(
        angle, expand=True, fillcolor=245, resample=Image.Resampling.BICUBIC
    )
    img = ImageEnhance.Contrast(img).enhance(rng.uniform(0.8, 1.1))
    img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.92, 1.05))
    arr = np.asarray(img, dtype=np.float32)
    noise = np.random.default_rng(rng.randint(0, 2**31)).normal(
        0, rng.uniform(3, 12) * strength, arr.shape
    )
    img = Image.fromarray(np.clip(arr + noise, 0, 255).astype(np.uint8))
    return img.filter(ImageFilter.GaussianBlur(rng.uniform(0.2, 0.8) * strength))


def to_scan(pdf: bytes, rng: random.Random, *, as_pdf: bool) -> tuple[bytes, str]:
    """Return (file bytes, extension). Single-page JPEG, or a PDF made of page images."""
    pages = [degrade(p, rng) for p in load_page_images(pdf, dpi=rng.choice([150, 200]))]
    quality = rng.randint(55, 85)
    buf = io.BytesIO()
    if as_pdf:
        rgb = [p.convert("RGB") for p in pages]
        rgb[0].save(buf, format="PDF", save_all=True, append_images=rgb[1:], quality=quality)
        return buf.getvalue(), "pdf"
    pages[0].convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), "jpg"
