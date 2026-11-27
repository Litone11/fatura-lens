import csv
import io
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from api.deps import get_enqueue, get_storage
from api.main import app
from db.session import get_session
from eval.generator.dataset import load_ground_truth
from tests.conftest import pipeline_deps
from worker.pipeline import process_invoice

pytestmark = pytest.mark.db


@pytest.fixture
def client(db_session: Session, synthetic_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    deps = pipeline_deps(synthetic_dir, tmp_path)

    def session_override() -> Iterator[Session]:
        yield db_session

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_storage] = lambda: deps.storage
    app.dependency_overrides[get_enqueue] = lambda: (
        lambda invoice_id: process_invoice(db_session, invoice_id, deps) and None
    )
    client = TestClient(app)
    truths = load_ground_truth(synthetic_dir)[:12]
    files = [("files", (t.file, (synthetic_dir / t.file).read_bytes())) for t in truths]
    assert client.post("/invoices", files=files).status_code == 202
    try:
        yield client
    finally:
        app.dependency_overrides.clear()


def test_export_json(client: TestClient) -> None:
    approved = client.get("/invoices", params={"status": "auto_approved"}).json()["total"]
    data = client.get("/export.json").json()
    assert len(data) == approved > 0
    first = data[0]
    assert first["status"] == "auto_approved"
    assert first["supplier"]["nif"]
    assert first["lines"]
    assert first["vat_breakdown"]
    everything = client.get(
        "/export.json", params={"status": ["auto_approved", "needs_review", "duplicate"]}
    ).json()
    assert len(everything) == 12


def test_export_csv(client: TestClient) -> None:
    response = client.get("/export.csv")
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert rows
    assert {"supplier_nif", "gross_total", "atcud"} <= set(rows[0])

    with_lines = client.get("/export.csv", params={"lines": True, "sep": ";"})
    line_rows = list(csv.DictReader(io.StringIO(with_lines.text), delimiter=";"))
    assert len(line_rows) >= len(rows)
    assert line_rows[0]["line_description"]
