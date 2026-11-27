from typing import Any

import pytest
from fastapi.testclient import TestClient

import api.main as main


class _Conn:
    def __enter__(self) -> "_Conn":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, *args: Any) -> None:
        return None


class _Engine:
    def connect(self) -> _Conn:
        return _Conn()


class _Redis:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    def ping(self) -> bool:
        if not self.ok:
            raise ConnectionError("down")
        return True


@pytest.mark.parametrize(
    ("redis_ok", "code", "state"), [(True, 200, "ok"), (False, 503, "degraded")]
)
def test_health(monkeypatch: pytest.MonkeyPatch, redis_ok: bool, code: int, state: str) -> None:
    monkeypatch.setattr(main, "get_engine", lambda: _Engine())
    monkeypatch.setattr(main, "get_redis", lambda: _Redis(redis_ok))
    response = TestClient(main.app).get("/health")
    assert response.status_code == code
    assert response.json() == {"status": state, "database": True, "redis": redis_ok}
