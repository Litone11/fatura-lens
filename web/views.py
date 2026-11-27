"""Website pages: server-rendered HTML with Portuguese URLs, on top of the API's logic."""

from __future__ import annotations

import io
import math
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from starlette.datastructures import FormData, UploadFile

from api.deps import Enqueue, get_enqueue, get_storage
from api.intake import IntakeError, ingest, max_upload_bytes
from api.routes import export as export_api
from api.routes.invoices import detail, list_invoices, reprocess
from api.routes.review import review_invoice
from api.routes.stats import stats as api_stats
from api.schemas import ReviewRequest
from core.documents import load_page_images
from core.settings import get_settings
from core.storage import Storage
from db import repository
from db.models import Invoice, InvoiceStatus, Severity
from db.session import get_session
from web import auth, queries
from web.charts import SERIES, activity_chart
from web.fields import comparison_rows, page_marks
from web.presenters import (
    FIELDS,
    FINAL_STATUSES,
    eur,
    money_input,
    parse_money,
    plain_value,
    pt_date,
    seconds,
    status_info,
)
from web.templating import PageDep, render_public

router = APIRouter(include_in_schema=False)
SessionDep = Annotated[Session, Depends(get_session)]
StorageDep = Annotated[Storage, Depends(get_storage)]
EnqueueDep = Annotated[Enqueue, Depends(get_enqueue)]

S = InvoiceStatus
TABS: dict[str, tuple[str, tuple[InvoiceStatus, ...]]] = {
    "todas": ("Todas", ()),
    "rever": ("Para rever", (S.NEEDS_REVIEW, S.DUPLICATE)),
    "aprovadas": ("Aprovadas", (S.AUTO_APPROVED, S.APPROVED)),
    "rejeitadas": ("Rejeitadas", (S.REJECTED,)),
    "erros": ("Com erro", (S.FAILED,)),
    "processar": ("Em processamento", (S.PENDING, S.PROCESSING)),
}
PER_PAGE = 25
REVIEW_OPEN = {"needs_review", "duplicate"}
REVIEWABLE = REVIEW_OPEN | {"auto_approved"}
REPROCESSABLE = {"failed", "needs_review", "duplicate"}
# fields a reviewer can correct, in form order: (key, kind)
EDITABLE = [
    ("supplier_name", "text"),
    ("supplier_nif", "nif"),
    ("buyer_nif", "nif"),
    ("doc_number", "text"),
    ("atcud", "text"),
    ("issue_date", "date"),
    ("net_total", "money"),
    ("tax_total", "money"),
    ("gross_total", "money"),
]
RESOLUTIONS = {
    "approved": "Aprovada",
    "corrected": "Aprovada com correções",
    "rejected": "Rejeitada",
}


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _field(form: FormData, name: str, *, strip: bool = True) -> str:
    value = form.get(name)
    if not isinstance(value, str):
        return ""
    return value.strip() if strip else value


def _date(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def _int(text: str | None, default: int | None = None) -> int | None:
    try:
        return int(text) if text else default
    except ValueError:
        return default


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def invoice_name(invoice: Invoice | dict[str, Any]) -> str:
    if isinstance(invoice, dict):
        number, filename, ident = invoice["doc_number"], invoice["original_filename"], invoice["id"]
    else:
        number, filename, ident = invoice.doc_number, invoice.original_filename, invoice.id
    return number or filename or f"#{ident}"


# ------------------------------------------------------------------ sign-in


@router.get("/")
def home() -> RedirectResponse:
    return _redirect("/painel")


@router.get("/entrar")
def login_form(request: Request, db: SessionDep, next: str | None = None) -> Response:
    if auth.user_count(db) == 0:
        return _redirect("/configurar")
    try:
        auth.current_user(request, db)
        return _redirect(auth.safe_next(next))
    except auth.LoginRequired:
        pass
    return render_public(request, "login.html", next=auth.safe_next(next), email="")


@router.post("/entrar")
async def login(request: Request, db: SessionDep) -> Response:
    form = await request.form()
    auth.check_csrf(request, _field(form, "csrf"))
    email = _field(form, "email")
    target = auth.safe_next(_field(form, "next"))
    key = auth.normalize_email(email)
    if auth.throttled(key):
        return render_public(
            request,
            "login.html",
            429,
            error="Demasiadas tentativas falhadas. Tente de novo daqui a 15 minutos.",
            email=email,
            next=target,
        )
    user = auth.authenticate(db, email, _field(form, "password", strip=False))
    if user is None:
        auth.record_failure(key)
        return render_public(
            request,
            "login.html",
            400,
            error="E-mail ou palavra-passe incorretos.",
            email=email,
            next=target,
        )
    auth.clear_failures(key)
    db.commit()
    auth.start_session(request, user)
    return _redirect(target)


@router.get("/configurar")
def setup_form(request: Request, db: SessionDep) -> Response:
    if auth.user_count(db) > 0:
        return _redirect("/entrar")
    return render_public(request, "setup.html", name="", email="")


@router.post("/configurar")
async def setup(request: Request, db: SessionDep) -> Response:
    if auth.user_count(db) > 0:
        return _redirect("/entrar")
    form = await request.form()
    auth.check_csrf(request, _field(form, "csrf"))
    name, email = _field(form, "name"), _field(form, "email")
    password = _field(form, "password", strip=False)
    if not name:
        problem: str | None = "Indique o seu nome."
    elif "@" not in email or "." not in email.rsplit("@", 1)[-1]:
        problem = "Indique um e-mail válido."
    else:
        problem = auth.password_problem(password, _field(form, "confirm", strip=False))
    if problem:
        return render_public(request, "setup.html", 400, error=problem, name=name, email=email)
    user = auth.create_user(db, email, name, password)
    db.commit()
    auth.start_session(request, user)
    auth.flash(request, "Conta criada. Pode começar por carregar faturas.")
    return _redirect("/painel")


@router.post("/sair")
async def logout(request: Request) -> Response:
    form = await request.form()
    auth.check_csrf(request, _field(form, "csrf"))
    auth.end_session(request)
    auth.flash(request, "Sessão terminada.")
    return _redirect("/entrar")


# ------------------------------------------------------------------ dashboard


@router.get("/painel")
def dashboard(page: PageDep) -> HTMLResponse:
    db = page.db
    activity = queries.daily_activity(db, 30)
    stats = api_stats(db)
    by_status = stats.by_status
    decided = sum(
        by_status.get(s, 0)
        for s in ("auto_approved", "needs_review", "approved", "rejected", "duplicate")
    )
    return page.render(
        "dashboard.html",
        section="painel",
        stats=stats,
        decided=decided,
        auto_count=by_status.get("auto_approved", 0),
        waiting=by_status.get("pending", 0) + by_status.get("processing", 0),
        approved_value=queries.approved_value(db),
        activity=activity,
        chart=activity_chart(activity),
        series=SERIES,
        failures=queries.top_failures(db),
        queue=queries.queue_items(db, limit=5),
        recent=list_invoices(db, limit=8).items,
    )


# ------------------------------------------------------------------ invoice list


@router.get("/faturas")
def invoices(
    page: PageDep,
    estado: str = "todas",
    q: str = "",
    de: str = "",
    ate: str = "",
    pagina: str = "1",
) -> HTMLResponse:
    tab = estado if estado in TABS else "todas"
    number = max(_int(pagina, 1) or 1, 1)
    q = q.strip()
    result = list_invoices(
        page.db,
        status_=list(TABS[tab][1]) or None,
        q=q or None,
        date_from=_date(de),
        date_to=_date(ate),
        limit=PER_PAGE,
        offset=(number - 1) * PER_PAGE,
    )
    counts = api_stats(page.db)
    tabs = [
        (
            key,
            label,
            sum(counts.by_status.get(s.value, 0) for s in statuses) if statuses else counts.total,
        )
        for key, (label, statuses) in TABS.items()
    ]
    base = {"estado": tab, "q": q, "de": de, "ate": ate}

    def url(**changes: Any) -> str:
        params = {k: v for k, v in {**base, **changes}.items() if v and v != "todas"}
        if params.get("pagina") == 1:
            params.pop("pagina")
        return "/faturas" + (f"?{urlencode(params)}" if params else "")

    period = {k: v for k, v in {"de": de, "ate": ate}.items() if _date(v)}
    return page.render(
        "invoices.html",
        section="faturas",
        tabs=tabs,
        tab=tab,
        q=q,
        de=de,
        ate=ate,
        result=result,
        number=number,
        pages=max(1, math.ceil(result.total / PER_PAGE)),
        url=url,
        export_query=urlencode(period),
        filtered=bool(q or period or tab != "todas"),
    )


# ------------------------------------------------------------------ one invoice


def current_values(data: dict[str, Any]) -> dict[str, str]:
    """The invoice's stored values, in the form the review fields use."""
    supplier = data["supplier"] or {}

    def money(value: Any) -> str:
        return "" if value is None else f"{Decimal(str(value)):.2f}"

    issue = data["issue_date"]
    return {
        "supplier_name": supplier.get("name") or "",
        "supplier_nif": supplier.get("nif") or "",
        "buyer_nif": data["buyer_nif"] or "",
        "doc_number": data["doc_number"] or "",
        "atcud": data["atcud"] or "",
        "issue_date": issue.isoformat() if issue else "",
        "net_total": money(data["net_total"]),
        "tax_total": money(data["tax_total"]),
        "gross_total": money(data["gross_total"]),
    }


def display(value: str | None, kind: str) -> str:
    if value is None or value == "":
        return "—"
    if kind == "money":
        return eur(value)
    if kind == "date":
        return pt_date(value)
    return plain_value(value)


def form_value(value: str | None, kind: str) -> str:
    if value is None:
        return ""
    return money_input(value) if kind == "money" else value


def _history(data: dict[str, Any]) -> list[tuple[datetime, str, str | None]]:
    events: list[tuple[datetime, str, str | None]] = [
        (data["created_at"], "Carregada", data["original_filename"])
    ]
    status = str(data["status"])
    if data["processed_at"]:
        took = f"Leitura e verificação em {seconds(data['processing_ms'])}"
        if status == "failed":
            events.append((data["processed_at"], "O processamento falhou", None))
        elif status == "auto_approved":
            events.append((data["processed_at"], "Aprovada automaticamente", took))
        else:
            events.append((data["processed_at"], "Processada", took))
    for task in data["review_tasks"]:
        events.append((task["created_at"], "Enviada para revisão", None))
        if task["resolved_at"] and task["resolution"]:
            who = f" por {task['assigned_to']}" if task["assigned_to"] else ""
            label = RESOLUTIONS.get(str(task["resolution"]), str(task["resolution"]))
            events.append((task["resolved_at"], label + who, task["notes"]))
    return sorted(events, key=lambda e: e[0])


@router.get("/faturas/{invoice_id}")
def invoice_page(
    invoice_id: int, page: PageDep, storage: StorageDep, fila: str = ""
) -> HTMLResponse:
    invoice = repository.get_invoice(page.db, invoice_id)
    if invoice is None:
        return page.render(
            "error.html",
            404,
            title="Fatura não encontrada",
            message=f"Não existe nenhuma fatura com o número {invoice_id}.",
        )
    data = detail(invoice, storage).model_dump()
    status = str(data["status"])
    results = data["validation_results"]
    blocking = [r for r in results if not r["passed"] and r["severity"] != Severity.INFO]
    notices = [r for r in results if not r["passed"] and r["severity"] == Severity.INFO]
    passed = [r for r in results if r["passed"]]
    failing_fields = {r["field"] for r in blocking if r["field"]}
    rows = comparison_rows(data)
    kinds = {row.key: row.kind for row in rows}
    values = current_values(data)
    in_queue = fila == "1" and status in REVIEW_OPEN
    queue = queries.queue_ids(page.db) if in_queue else []
    resolved = [t for t in data["review_tasks"] if t["resolved_at"]]
    return page.render(
        "invoice.html",
        section="revisao" if in_queue else "faturas",
        inv=data,
        status=status,
        name=invoice_name(data),
        rows=rows,
        rows_by_key={row.key: row for row in rows},
        kinds=kinds,
        fields=FIELDS,
        last_review=max(resolved, key=lambda t: t["resolved_at"]) if resolved else None,
        values=values,
        corrections=data["corrections"] or {},
        blocking=blocking,
        notices=notices,
        passed=passed,
        failing_fields=failing_fields,
        marks=page_marks(data, invoice.text_boxes or [], failing_fields),
        page_numbers=range(1, (data["page_count"] or 1) + 1),
        editable_fields=EDITABLE,
        review_open=status in REVIEW_OPEN,
        reviewable=status in REVIEWABLE,
        reprocessable=status in REPROCESSABLE,
        in_queue=in_queue,
        queue_position=(queue.index(invoice_id) + 1) if invoice_id in queue else None,
        queue_total=len(queue),
        history=_history(data),
        display=display,
        form_value=form_value,
        final=status in FINAL_STATUSES,
    )


@router.post("/faturas/{invoice_id}/decisao")
async def decide(invoice_id: int, page: PageDep, storage: StorageDep) -> Response:
    request = page.request
    form = await request.form()
    auth.check_csrf(request, _field(form, "csrf"))
    back = f"/faturas/{invoice_id}" + ("?fila=1" if _field(form, "fila") == "1" else "")
    invoice = repository.get_invoice(page.db, invoice_id)
    if invoice is None:
        raise HTTPException(404)
    action = _field(form, "action")
    if action not in ("approve", "reject"):
        auth.flash(request, "Escolha aprovar ou rejeitar.", "bad")
        return _redirect(back)

    corrections: dict[str, str | float | None] = {}
    if action == "approve":
        current = current_values(detail(invoice).model_dump())
        try:
            for key, kind in EDITABLE:
                if f"f_{key}" not in form:
                    continue
                raw = _field(form, f"f_{key}")
                new = parse_money(raw) if kind == "money" else (raw or None)
                if (new or "") != current[key]:
                    corrections[key] = new
        except ValueError as exc:
            auth.flash(request, f"{exc}. Corrija o valor e tente de novo.", "bad")
            return _redirect(back)

    name = invoice_name(invoice)
    try:
        review_invoice(
            invoice_id,
            ReviewRequest(
                action=action,
                corrections=corrections,
                notes=_field(form, "notes") or None,
                reviewer=page.user.name,
            ),
            page.db,
            storage,
        )
    except HTTPException as exc:
        page.db.rollback()
        auth.flash(request, f"Não foi possível guardar a decisão: {exc.detail}", "bad")
        return _redirect(back)

    if action == "reject":
        auth.flash(request, f"Fatura {name} rejeitada.")
    elif corrections:
        changed = _plural(len(corrections), "campo corrigido", "campos corrigidos")
        auth.flash(request, f"Fatura {name} aprovada ({changed}).")
    else:
        auth.flash(request, f"Fatura {name} aprovada.")

    if _field(form, "fila") == "1":
        following = queries.next_in_queue(page.db, invoice_id)
        if following is None:
            auth.flash(request, "Não há mais faturas para rever.")
            return _redirect("/revisao")
        return _redirect(f"/faturas/{following}?fila=1")
    return _redirect(f"/faturas/{invoice_id}")


@router.post("/faturas/{invoice_id}/reprocessar")
async def reprocess_page(invoice_id: int, page: PageDep, enqueue: EnqueueDep) -> Response:
    form = await page.request.form()
    auth.check_csrf(page.request, _field(form, "csrf"))
    try:
        reprocess(invoice_id, page.db, enqueue)
        auth.flash(page.request, "A fatura voltou à fila de processamento.")
    except HTTPException:
        page.db.rollback()
        auth.flash(page.request, "Esta fatura já foi revista e não pode ser reprocessada.", "bad")
    return _redirect(f"/faturas/{invoice_id}")


def _invoice_or_404(db: Session, invoice_id: int) -> Invoice:
    invoice = db.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404)
    return invoice


@router.get("/faturas/{invoice_id}/original")
def original(invoice_id: int, page: PageDep, storage: StorageDep) -> Response:
    invoice = _invoice_or_404(page.db, invoice_id)
    filename = invoice.original_filename or f"fatura-{invoice_id}"
    return Response(
        storage.read(invoice.source_file),
        media_type=invoice.media_type or "application/octet-stream",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/faturas/{invoice_id}/paginas/{number}.png")
def page_image(invoice_id: int, number: int, page: PageDep, storage: StorageDep) -> Response:
    invoice = _invoice_or_404(page.db, invoice_id)
    if number < 1:
        raise HTTPException(404)
    images = load_page_images(storage.read(invoice.source_file), dpi=150, max_pages=number)
    if number > len(images):
        raise HTTPException(404)
    buf = io.BytesIO()
    images[number - 1].save(buf, format="PNG", optimize=True)
    return Response(
        buf.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


# ------------------------------------------------------------------ review queue


@router.get("/revisao")
def review_queue(page: PageDep) -> HTMLResponse:
    return page.render("queue.html", section="revisao", items=queries.queue_items(page.db))


@router.get("/revisao/seguinte")
def review_next(page: PageDep, depois: str = "") -> Response:
    following = queries.next_in_queue(page.db, _int(depois))
    if following is None:
        auth.flash(page.request, "Não há faturas para rever.")
        return _redirect("/revisao")
    return _redirect(f"/faturas/{following}?fila=1")


# ------------------------------------------------------------------ upload


def _batch(db: Session, ids: list[int]) -> list[Invoice]:
    found = {
        i.id: i
        for i in db.scalars(
            select(Invoice).where(Invoice.id.in_(ids)).options(selectinload(Invoice.supplier))
        )
    }
    return [found[i] for i in ids if i in found]


@router.get("/carregar")
def upload_form(page: PageDep, lote: str = "") -> HTMLResponse:
    ids = [i for i in (_int(x) for x in lote.split(",")[:100]) if i is not None]
    batch = _batch(page.db, ids)
    return page.render(
        "upload.html",
        section="carregar",
        batch=batch,
        batch_ids=",".join(str(i.id) for i in batch),
        max_mb=get_settings().max_upload_mb,
    )


@router.post("/carregar")
async def upload(page: PageDep, storage: StorageDep, enqueue: EnqueueDep) -> Response:
    request = page.request
    form = await request.form()
    auth.check_csrf(request, _field(form, "csrf"))
    limit = max_upload_bytes()
    ids: list[int] = []
    to_enqueue: list[int] = []
    for upload in form.getlist("ficheiros"):
        if not isinstance(upload, UploadFile) or not upload.filename:
            continue
        data = await upload.read(limit + 1)
        try:
            intake = ingest(page.db, storage, upload.filename, data)
        except IntakeError as exc:
            reason = (
                f"tem mais de {get_settings().max_upload_mb} MB"
                if exc.kind == "too_large"
                else "não é um PDF nem uma imagem (PNG, JPEG, TIFF, WebP)"
            )
            auth.flash(request, f"{upload.filename} não foi carregado: {reason}.", "bad")
            continue
        ids.append(intake.invoice.id)
        if intake.already_uploaded:
            auth.flash(
                request,
                f"{upload.filename} já tinha sido carregado (fatura #{intake.invoice.id}).",
                "info",
            )
        else:
            to_enqueue.append(intake.invoice.id)
    page.db.commit()
    for invoice_id in to_enqueue:
        enqueue(invoice_id)
    if to_enqueue:
        auth.flash(
            request,
            _plural(len(to_enqueue), "fatura enviada", "faturas enviadas") + " para processamento.",
        )
    if not ids:
        if not any(isinstance(f, UploadFile) and f.filename for f in form.getlist("ficheiros")):
            auth.flash(request, "Escolha pelo menos um ficheiro.", "bad")
        return _redirect("/carregar")
    return _redirect("/carregar?lote=" + ",".join(map(str, ids)))


@router.get("/estado.json")
def statuses(page: PageDep, ids: str = "") -> JSONResponse:
    wanted = [i for i in (_int(x) for x in ids.split(",")[:100]) if i is not None]
    items = []
    for invoice in _batch(page.db, wanted):
        info = status_info(invoice.status)
        items.append(
            {
                "id": invoice.id,
                "status": str(invoice.status),
                "label": info.label,
                "short": info.short,
                "tone": info.tone,
                "icon": info.icon,
                "final": str(invoice.status) in FINAL_STATUSES,
                "supplier": (invoice.supplier.name or invoice.supplier.nif)
                if invoice.supplier
                else None,
                "number": invoice.doc_number,
                "total": eur(invoice.gross_total) if invoice.gross_total is not None else None,
            }
        )
    return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ export


@router.get("/exportar.csv")
def export_csv(page: PageDep, de: str = "", ate: str = "", linhas: str = "") -> Response:
    csv = export_api.export_csv(
        page.db,
        status_=None,
        date_from=_date(de),
        date_to=_date(ate),
        lines=linhas == "1",
        sep=";",
    )
    name = "faturas-aprovadas-linhas.csv" if linhas == "1" else "faturas-aprovadas.csv"
    return Response(
        b"\xef\xbb\xbf" + bytes(csv.body),  # BOM: Excel then reads the accents correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/exportar.json")
def export_json(page: PageDep, de: str = "", ate: str = "") -> Response:
    data = export_api.export_json(page.db, status_=None, date_from=_date(de), date_to=_date(ate))
    return JSONResponse(
        jsonable_encoder(data),
        headers={"Content-Disposition": 'attachment; filename="faturas-aprovadas.json"'},
    )
