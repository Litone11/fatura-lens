"""Content-addressed file storage for uploaded documents (local directory / volume)."""

from __future__ import annotations

from pathlib import Path

from core.documents import sha256_hex
from core.settings import get_settings

_EXTENSIONS = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/tiff": "tif",
    "image/bmp": "bmp",
    "image/webp": "webp",
}


class Storage:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or get_settings().storage_dir

    def save(self, data: bytes, media_type: str) -> str:
        """Store ``data`` and return its key (``<sha256>.<ext>``). Idempotent."""
        key = f"{sha256_hex(data)}.{_EXTENSIONS.get(media_type, 'bin')}"
        path = self.root / key
        if not path.exists():
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        return key

    def path(self, key: str) -> Path:
        resolved = (self.root / key).resolve()
        if self.root.resolve() not in resolved.parents:
            raise ValueError(f"invalid storage key {key!r}")
        return resolved

    def read(self, key: str) -> bytes:
        return self.path(key).read_bytes()
