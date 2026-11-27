"""Thin HTTP client for the FaturaLens API (the UI never touches the database)."""

from __future__ import annotations

import os
from typing import Any

import httpx


class ApiError(RuntimeError):
    pass


class ApiClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None) -> None:
        headers = {}
        key = api_key if api_key is not None else os.environ.get("API_KEY")
        if key:
            headers["X-API-Key"] = key
        self._http = httpx.Client(
            base_url=base_url or os.environ.get("API_URL", "http://localhost:8000"),
            headers=headers,
            timeout=60,
        )

    def _get(self, path: str, **params: Any) -> Any:
        response = self._http.get(path, params={k: v for k, v in params.items() if v is not None})
        return self._json(response)

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        if response.is_error:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ApiError(f"{response.status_code}: {detail}")
        return response.json()

    def health(self) -> dict[str, Any]:
        return self._json(self._http.get("/health"))  # type: ignore[no-any-return]

    def stats(self) -> dict[str, Any]:
        return self._get("/stats")  # type: ignore[no-any-return]

    def invoices(
        self, status: list[str] | None = None, q: str | None = None, limit: int = 200
    ) -> dict[str, Any]:
        return self._get("/invoices", status=status or None, q=q or None, limit=limit)  # type: ignore[no-any-return]

    def review_queue(self) -> list[dict[str, Any]]:
        return self._get("/review/queue")  # type: ignore[no-any-return]

    def invoice(self, invoice_id: int) -> dict[str, Any]:
        return self._get(f"/invoices/{invoice_id}")  # type: ignore[no-any-return]

    def boxes(self, invoice_id: int) -> list[dict[str, Any]]:
        return self._get(f"/invoices/{invoice_id}/boxes")  # type: ignore[no-any-return]

    def page_png(self, invoice_id: int, page: int, dpi: int = 110) -> bytes:
        response = self._http.get(f"/invoices/{invoice_id}/pages/{page}", params={"dpi": dpi})
        if response.is_error:
            raise ApiError(f"{response.status_code}: {response.text}")
        return response.content

    def upload(self, files: list[tuple[str, bytes]]) -> list[dict[str, Any]]:
        response = self._http.post("/invoices", files=[("files", f) for f in files])
        return self._json(response)  # type: ignore[no-any-return]

    def review(
        self,
        invoice_id: int,
        action: str,
        corrections: dict[str, Any] | None = None,
        notes: str | None = None,
        reviewer: str | None = None,
    ) -> dict[str, Any]:
        body = {
            "action": action,
            "corrections": corrections or {},
            "notes": notes,
            "reviewer": reviewer,
        }
        return self._json(self._http.post(f"/invoices/{invoice_id}/review", json=body))  # type: ignore[no-any-return]

    def reprocess(self, invoice_id: int) -> dict[str, Any]:
        return self._json(self._http.post(f"/invoices/{invoice_id}/reprocess"))  # type: ignore[no-any-return]

    def export(self, fmt: str, **params: Any) -> bytes:
        response = self._http.get(f"/export.{fmt}", params=params)
        if response.is_error:
            raise ApiError(f"{response.status_code}: {response.text}")
        return response.content
