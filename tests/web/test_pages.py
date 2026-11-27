"""The website end to end: first account, sign-in, upload, review queue, decision, export."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from api.deps import get_enqueue, get_storage
from api.main import app
from db.session import get_session
from eval.generator.dataset import GroundTruth, load_ground_truth
from tests.conftest import pipeline_deps
from web import queries
from worker.pipeline import process_invoice

pytestmark = pytest.mark.db

PASSWORD = "uma palavra-passe longa"


@pytest.fixture
def client(
    db_session: Session, synthetic_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    deps = pipeline_deps(synthetic_dir, tmp_path)

    def session_override() -> Iterator[Session]:
        yield db_session

    def enqueue_now(invoice_id: int) -> None:
        process_invoice(db_session, invoice_id, deps)

    monkeypatch.setattr(queries, "worker_online", lambda: True)
    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_storage] = lambda: deps.storage
    app.dependency_overrides[get_enqueue] = lambda: enqueue_now
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def csrf(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match, "no csrf field on the page"
    return match.group(1)


def create_first_account(client: TestClient) -> None:
    form = client.get("/configurar")
    assert form.status_code == 200
    response = client.post(
        "/configurar",
        data={
            "csrf": csrf(form.text),
            "name": "Ana Silva",
            "email": "Ana@Empresa.pt",
            "password": PASSWORD,
            "confirm": PASSWORD,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/painel"


def first(synthetic_dir: Path, error: str | None) -> GroundTruth:
    return next(t for t in load_ground_truth(synthetic_dir) if t.injected_error == error)


def upload(client: TestClient, synthetic_dir: Path, *truths: GroundTruth) -> list[int]:
    page = client.get("/carregar")
    files = [("ficheiros", (t.file, (synthetic_dir / t.file).read_bytes())) for t in truths]
    response = client.post(
        "/carregar", data={"csrf": csrf(page.text)}, files=files, follow_redirects=False
    )
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert location.startswith("/carregar?lote=")
    return [int(i) for i in location.split("=", 1)[1].split(",")]


def test_pages_need_an_account(client: TestClient) -> None:
    response = client.get("/painel", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/entrar?next=/painel"
    # no account exists yet: sign-in sends you to create the first one
    assert client.get("/entrar", follow_redirects=False).headers["location"] == "/configurar"
    assert client.get("/estado.json?ids=1").status_code == 401
    # the JSON API is unaffected
    assert client.get("/health").status_code in (200, 503)


def test_first_account_then_sign_in(client: TestClient) -> None:
    create_first_account(client)
    dashboard = client.get("/painel")
    assert dashboard.status_code == 200
    assert "Ana Silva" in dashboard.text
    assert "Content-Security-Policy" in dashboard.headers
    # the setup page closes once an account exists
    assert client.get("/configurar", follow_redirects=False).headers["location"] == "/entrar"

    logout = client.post("/sair", data={"csrf": csrf(dashboard.text)}, follow_redirects=False)
    assert logout.headers["location"] == "/entrar"
    assert client.get("/painel", follow_redirects=False).status_code == 303

    login = client.get("/entrar")
    wrong = client.post(
        "/entrar",
        data={"csrf": csrf(login.text), "email": "ana@empresa.pt", "password": "nope", "next": ""},
    )
    assert wrong.status_code == 400
    assert "E-mail ou palavra-passe incorretos" in wrong.text
    right = client.post(
        "/entrar",
        data={
            "csrf": csrf(wrong.text),
            "email": "ANA@empresa.pt ",
            "password": PASSWORD,
            "next": "/faturas",
        },
        follow_redirects=False,
    )
    assert right.status_code == 303
    assert right.headers["location"] == "/faturas"


def test_forms_need_the_csrf_token(client: TestClient) -> None:
    create_first_account(client)
    response = client.post("/carregar", data={"csrf": "forged"})
    assert response.status_code == 400
    assert "O formulário expirou" in response.text


def test_upload_review_and_export(client: TestClient, synthetic_dir: Path) -> None:
    create_first_account(client)
    clean = first(synthetic_dir, None)
    bad = first(synthetic_dir, "missing_qr")
    clean_id, bad_id = upload(client, synthetic_dir, clean, bad)

    batch = client.get(f"/carregar?lote={clean_id},{bad_id}")
    assert batch.status_code == 200
    assert "Este carregamento" in batch.text
    status = client.get(f"/estado.json?ids={clean_id},{bad_id}").json()["items"]
    assert [(i["id"], i["status"], i["final"]) for i in status] == [
        (clean_id, "auto_approved", True),
        (bad_id, "needs_review", True),
    ]

    listing = client.get("/faturas")
    assert listing.status_code == 200
    assert f'data-href="/faturas/{clean_id}"' in listing.text
    to_review = client.get("/faturas?estado=rever")
    assert f'data-href="/faturas/{bad_id}"' in to_review.text
    assert f'data-href="/faturas/{clean_id}"' not in to_review.text

    approved = client.get(f"/faturas/{clean_id}")
    assert approved.status_code == 200
    assert "Confere com o QR code da AT" in approved.text
    assert "verificações passaram" in approved.text
    image = client.get(f"/faturas/{clean_id}/paginas/1.png")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert client.get(f"/faturas/{clean_id}/paginas/9.png").status_code == 404
    assert client.get(f"/faturas/{clean_id}/original").status_code == 200

    queue = client.get("/revisao")
    assert f"/faturas/{bad_id}?fila=1" in queue.text
    start = client.get("/revisao/seguinte", follow_redirects=False)
    assert start.headers["location"] == f"/faturas/{bad_id}?fila=1"

    review = client.get(f"/faturas/{bad_id}?fila=1")
    assert "Precisa de revisão" in review.text
    assert "Sem QR code" in review.text  # the failed check, explained in Portuguese
    decision = client.post(
        f"/faturas/{bad_id}/decisao",
        data={
            "csrf": csrf(review.text),
            "fila": "1",
            "action": "approve",
            "f_gross_total": "1.000,50",
            "f_doc_number": review_value(review.text, "doc_number"),
            "notes": "confirmado com o original em papel",
        },
        follow_redirects=False,
    )
    assert decision.status_code == 303
    assert decision.headers["location"] == "/revisao"  # the queue is now empty
    done = client.get(f"/faturas/{bad_id}")
    assert "Aprovada por Ana Silva" in done.text
    assert "Corrigido para 1.000,50" in done.text
    assert "confirmado com o original em papel" in done.text

    export = client.get("/exportar.csv")
    assert export.status_code == 200
    assert export.content.startswith(b"\xef\xbb\xbf")
    assert export.text.count("\n") == 3  # header + both approved invoices
    assert client.get("/exportar.json").json()


def review_value(html: str, key: str) -> str:
    match = re.search(rf'name="f_{key}"[^>]*value="([^"]*)"', html, flags=re.S)
    assert match
    return match.group(1)


def test_override_an_auto_approval_is_recorded(client: TestClient, synthetic_dir: Path) -> None:
    create_first_account(client)
    [invoice_id] = upload(client, synthetic_dir, first(synthetic_dir, None))
    page = client.get(f"/faturas/{invoice_id}")
    assert "Rever esta fatura manualmente" in page.text
    client.post(
        f"/faturas/{invoice_id}/decisao",
        data={"csrf": csrf(page.text), "action": "reject", "notes": "não é da empresa"},
    )
    rejected = client.get(f"/faturas/{invoice_id}")
    assert "Rejeitada por Ana Silva" in rejected.text
    assert "não é da empresa" in rejected.text


def test_missing_pages_are_friendly(client: TestClient) -> None:
    create_first_account(client)
    missing = client.get("/faturas/999999")
    assert missing.status_code == 404
    assert "Fatura não encontrada" in missing.text
    assert client.get("/faturas/abc").status_code == 404
    assert "Página não encontrada" in client.get("/faturas/abc").text
