from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

import api.deps
from api.deps import get_enqueue, get_storage
from api.main import app
from core.settings import Settings
from db.session import get_session
from eval.generator.dataset import GroundTruth, load_ground_truth
from tests.conftest import pipeline_deps
from worker.pipeline import process_invoice

pytestmark = pytest.mark.db


@pytest.fixture
def client(db_session: Session, synthetic_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    deps = pipeline_deps(synthetic_dir, tmp_path)

    def session_override() -> Iterator[Session]:
        yield db_session

    def enqueue_now(invoice_id: int) -> None:
        process_invoice(db_session, invoice_id, deps)

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_storage] = lambda: deps.storage
    app.dependency_overrides[get_enqueue] = lambda: enqueue_now
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def upload(client: TestClient, synthetic_dir: Path, truth: GroundTruth) -> dict:  # type: ignore[type-arg]
    content = (synthetic_dir / truth.file).read_bytes()
    response = client.post("/invoices", files=[("files", (truth.file, content))])
    assert response.status_code == 202, response.text
    [result] = response.json()
    return result  # type: ignore[no-any-return]


def first(synthetic_dir: Path, error: str | None) -> GroundTruth:
    return next(t for t in load_ground_truth(synthetic_dir) if t.injected_error == error)


def test_upload_and_detail(client: TestClient, synthetic_dir: Path) -> None:
    truth = first(synthetic_dir, None)
    result = upload(client, synthetic_dir, truth)
    detail = client.get(f"/invoices/{result['id']}").json()
    assert detail["status"] == "auto_approved"
    assert detail["supplier"]["nif"] == truth.extraction.supplier.nif
    assert detail["qr"]["atcud"] == truth.extraction.atcud
    assert detail["extraction"]["gross_total"] == truth.extraction.gross_total
    assert detail["page_count"] == 1
    assert detail["failed_checks"] == 0 or all(
        r["severity"] == "info" for r in detail["validation_results"] if not r["passed"]
    )
    assert len(detail["lines"]) == len(truth.extraction.lines)


def test_same_file_twice_is_not_reprocessed(client: TestClient, synthetic_dir: Path) -> None:
    truth = first(synthetic_dir, None)
    a = upload(client, synthetic_dir, truth)
    b = upload(client, synthetic_dir, truth)
    assert b["id"] == a["id"]
    assert b["already_uploaded"] is True


def test_rejects_unsupported_files(client: TestClient) -> None:
    response = client.post("/invoices", files=[("files", ("notes.txt", b"hello"))])
    assert response.status_code == 415


def test_list_filters(client: TestClient, synthetic_dir: Path) -> None:
    ok = upload(client, synthetic_dir, first(synthetic_dir, None))
    bad = upload(client, synthetic_dir, first(synthetic_dir, "missing_qr"))
    listing = client.get("/invoices", params={"status": "needs_review"}).json()
    assert [i["id"] for i in listing["items"]] == [bad["id"]]
    assert listing["items"][0]["failed_checks"] >= 1
    everything = client.get("/invoices").json()
    assert everything["total"] == 2
    assert {i["id"] for i in everything["items"]} == {ok["id"], bad["id"]}
    queue = client.get("/review/queue").json()
    assert [i["id"] for i in queue] == [bad["id"]]


def test_file_page_and_boxes(client: TestClient, synthetic_dir: Path) -> None:
    result = upload(client, synthetic_dir, first(synthetic_dir, None))
    file = client.get(f"/invoices/{result['id']}/file")
    assert file.status_code == 200
    page = client.get(f"/invoices/{result['id']}/pages/1", params={"dpi": 60})
    assert page.headers["content-type"] == "image/png"
    assert page.content.startswith(b"\x89PNG")
    assert client.get(f"/invoices/{result['id']}/pages/9").status_code == 404
    assert client.get(f"/invoices/{result['id']}/boxes").json()[0]["text"] == "Total"
    assert client.get("/invoices/999999").status_code == 404


def test_review_approve_with_corrections(client: TestClient, synthetic_dir: Path) -> None:
    truth = (
        first(synthetic_dir, "printed_total_mismatch")
        if any(
            t.injected_error == "printed_total_mismatch" for t in load_ground_truth(synthetic_dir)
        )
        else first(synthetic_dir, "missing_qr")
    )
    result = upload(client, synthetic_dir, truth)
    assert client.get(f"/invoices/{result['id']}").json()["status"] == "needs_review"
    response = client.post(
        f"/invoices/{result['id']}/review",
        json={
            "action": "approve",
            "corrections": {"gross_total": "100.50", "issue_date": "2026-01-02"},
            "notes": "checked against paper copy",
            "reviewer": "ana",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "approved"
    assert body["gross_total"] == "100.50"
    assert body["issue_date"] == "2026-01-02"
    assert body["corrections"]["gross_total"] == "100.50"
    [task] = body["review_tasks"]
    assert task["resolution"] == "corrected"
    assert task["assigned_to"] == "ana"
    # already approved → cannot be reviewed again
    again = client.post(f"/invoices/{result['id']}/review", json={"action": "reject"})
    assert again.status_code == 409


def test_review_reject_and_invalid_corrections(client: TestClient, synthetic_dir: Path) -> None:
    result = upload(client, synthetic_dir, first(synthetic_dir, "missing_qr"))
    bad = client.post(
        f"/invoices/{result['id']}/review",
        json={"action": "approve", "corrections": {"status": "approved"}},
    )
    assert bad.status_code == 422
    bad_date = client.post(
        f"/invoices/{result['id']}/review",
        json={"action": "approve", "corrections": {"issue_date": "31/02/2026"}},
    )
    assert bad_date.status_code == 422
    rejected = client.post(f"/invoices/{result['id']}/review", json={"action": "reject"})
    assert rejected.json()["status"] == "rejected"


def test_reprocess(client: TestClient, synthetic_dir: Path) -> None:
    result = upload(client, synthetic_dir, first(synthetic_dir, "missing_qr"))
    response = client.post(f"/invoices/{result['id']}/reprocess")
    assert response.status_code == 202
    assert client.get(f"/invoices/{result['id']}").json()["status"] == "needs_review"


def test_stats(client: TestClient, synthetic_dir: Path) -> None:
    upload(client, synthetic_dir, first(synthetic_dir, None))
    upload(client, synthetic_dir, first(synthetic_dir, "missing_qr"))
    stats = client.get("/stats").json()
    assert stats["total"] == 2
    assert stats["by_status"] == {"auto_approved": 1, "needs_review": 1}
    assert stats["auto_approval_rate"] == 0.5


def test_api_key(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api.deps, "get_settings", lambda: Settings(api_key=SecretStr("s3cret")))
    assert client.get("/stats").status_code == 401
    assert client.get("/stats", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/stats", headers={"X-API-Key": "s3cret"}).status_code == 200
