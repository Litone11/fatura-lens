import json
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

import worker.events
from core.settings import Settings
from db.models import WebhookDelivery
from eval.generator.dataset import load_ground_truth
from tests.conftest import pipeline_deps
from tests.worker.test_pipeline import add_invoice
from worker.pipeline import process_invoice
from worker.webhooks import SIGNATURE_HEADER, WebhookError, deliver, sign

pytestmark = pytest.mark.db

SETTINGS = Settings(webhook_url="https://erp.example.test/hook", webhook_secret=SecretStr("k3y"))


@pytest.fixture
def invoice_id(db_session: Session, synthetic_dir: Path, tmp_path: Path) -> int:
    deps = pipeline_deps(synthetic_dir, tmp_path)
    truth = next(t for t in load_ground_truth(synthetic_dir) if t.injected_error is None)
    invoice = add_invoice(db_session, deps.storage, synthetic_dir / truth.file)
    process_invoice(db_session, invoice.id, deps)
    return invoice.id


def mock_client(status: int, seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, text="ok" if status < 300 else "nope")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_successful_delivery_is_signed_and_recorded(db_session: Session, invoice_id: int) -> None:
    seen: list[httpx.Request] = []
    status = deliver(
        invoice_id, settings=SETTINGS, client=mock_client(200, seen), session=db_session
    )
    assert status == 200
    [request] = seen
    assert str(request.url) == SETTINGS.webhook_url
    assert request.headers[SIGNATURE_HEADER] == sign(request.content, "k3y")
    payload = json.loads(request.content)
    assert payload["event"] == "invoice.approved"
    assert payload["invoice"]["id"] == invoice_id
    assert payload["invoice"]["gross_total"]
    [record] = db_session.scalars(select(WebhookDelivery)).all()
    assert record.success
    assert record.delivery_id == payload["delivery_id"]


def test_failed_delivery_raises_for_retry(db_session: Session, invoice_id: int) -> None:
    with pytest.raises(WebhookError, match="HTTP 500"):
        deliver(invoice_id, settings=SETTINGS, client=mock_client(500, []), session=db_session)
    [record] = db_session.scalars(select(WebhookDelivery)).all()
    assert not record.success
    assert record.status_code == 500


def test_no_url_configured_is_noop(db_session: Session, invoice_id: int) -> None:
    assert deliver(invoice_id, settings=Settings(webhook_url=None), session=db_session) == 0


def test_signature() -> None:
    assert sign(b"{}", "secret").startswith("sha256=")
    assert sign(b"{}", "secret") != sign(b"{ }", "secret")


def test_approval_enqueues_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(worker.events, "get_settings", lambda: SETTINGS)
    monkeypatch.setattr(
        "worker.webhooks.enqueue_webhook", lambda invoice_id: calls.append(invoice_id)
    )
    worker.events.on_invoice_approved(7)
    assert calls == [7]
