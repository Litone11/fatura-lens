from __future__ import annotations

import io
from typing import Any

import streamlit as st
from PIL import Image

from ui.client import ApiError
from ui.common import client, eur, invoice_label, status_label
from ui.highlight import comparison_rows, find_boxes, highlight, values_for_field, variants

CORRECTABLE = [
    ("supplier_nif", "NIF fornecedor"),
    ("supplier_name", "Nome fornecedor"),
    ("buyer_nif", "NIF cliente"),
    ("doc_number", "Número"),
    ("atcud", "ATCUD"),
    ("issue_date", "Data (AAAA-MM-DD)"),
    ("net_total", "Total s/ IVA"),
    ("tax_total", "IVA"),
    ("gross_total", "Total"),
]
REVIEWABLE = {"needs_review", "duplicate", "auto_approved"}


def _current_value(inv: dict[str, Any], key: str) -> str:
    if key == "supplier_nif":
        return (inv.get("supplier") or {}).get("nif") or ""
    if key == "supplier_name":
        return (inv.get("supplier") or {}).get("name") or ""
    value = inv.get(key)
    return "" if value is None else str(value)


def _page_image(inv: dict[str, Any], page: int, failing_fields: list[str]) -> Image.Image:
    png = client().page_png(inv["id"], page)
    image = Image.open(io.BytesIO(png))
    if not failing_fields:
        return image
    boxes = client().boxes(inv["id"])
    marked: list[dict[str, Any]] = []
    for field in failing_fields:
        values, kind = values_for_field(inv, field)
        needles = [v for value in values for v in variants(value, kind)]
        marked += find_boxes(boxes, needles, page)
    return highlight(image, marked)


def render_invoice(inv: dict[str, Any], *, allow_review: bool = True) -> None:
    failed = [r for r in inv["validation_results"] if not r["passed"]]
    blocking = [r for r in failed if r["severity"] != "info"]
    failing_fields = sorted({r["field"] for r in blocking if r["field"]})

    left, right = st.columns([3, 2], gap="large")
    with left:
        pages = inv.get("page_count") or 1
        page = st.number_input("Página", 1, pages, 1) if pages > 1 else 1
        st.image(_page_image(inv, int(page), failing_fields), use_container_width=True)
        st.caption("A vermelho: valores envolvidos nas verificações que falharam.")
    with right:
        st.markdown(f"### {status_label(inv['status'])}")
        for task in inv["review_tasks"]:
            if task["resolved_at"] is None:
                st.warning(task["reason"])
        if inv.get("qr_error"):
            st.error(f"QR ilegível: {inv['qr_error']}")
        if inv.get("error"):
            st.error(inv["error"])

        st.markdown("**QR code (verdade) vs. extração LLM**")
        st.dataframe(
            [
                {
                    "Campo": row.label,
                    "QR": row.qr or "—",
                    "LLM": row.extracted or "—",
                    "": "—" if row.matches is None else ("✅" if row.matches else "❌"),
                }
                for row in comparison_rows(inv)
            ],
            hide_index=True,
            use_container_width=True,
        )
        passed = [r["check_name"] for r in inv["validation_results"] if r["passed"]]
        with st.expander(f"Verificações ({len(blocking)} a bloquear)", expanded=bool(blocking)):
            for r in sorted(failed, key=lambda r: (r["severity"] == "info", r["check_name"])):
                icon = "ℹ️" if r["severity"] == "info" else "❌"
                detail = r["message"] or ""
                if r["expected"] is not None:
                    detail += f" — esperado `{r['expected']}`"
                if r["actual"] is not None:
                    detail += (
                        f", obtido `{r['actual']}`"
                        if r["expected"] is not None
                        else f" — obtido `{r['actual']}`"
                    )
                st.markdown(f"{icon} `{r['check_name']}` {detail}")
            if passed:
                st.caption(f"✅ {len(passed)} verificações passaram: " + ", ".join(sorted(passed)))

    st.markdown("#### Linhas")
    st.dataframe(
        [
            {
                "Descrição": ln["description"],
                "Qtd": ln["quantity"],
                "Preço": ln["unit_price"],
                "Desc.": ln["discount"],
                "IVA %": ln["vat_rate"],
                "Total": eur(ln["line_total"]),
            }
            for ln in inv["lines"]
        ],
        hide_index=True,
        use_container_width=True,
    )
    cost = inv.get("llm_cost")
    st.caption(
        f"Parser: {inv.get('parser') or '—'} · LLM: {inv.get('llm_model') or '—'} · "
        f"custo: {'—' if cost is None else f'$ {float(cost):.4f}'} · "
        f"tempo: {(inv.get('processing_ms') or 0) / 1000:.1f} s"
    )

    if allow_review and inv["status"] in REVIEWABLE:
        _review_form(inv)


def _review_form(inv: dict[str, Any]) -> None:
    st.markdown("#### Decisão")
    with st.form(f"review-{inv['id']}"):
        cols = st.columns(3)
        edited: dict[str, str] = {}
        for i, (key, label) in enumerate(CORRECTABLE):
            current = _current_value(inv, key)
            edited[key] = cols[i % 3].text_input(label, current, key=f"{inv['id']}-{key}")
        notes = st.text_input("Notas")
        reviewer = st.text_input("Revisor", st.session_state.get("reviewer", ""))
        approve, reject = st.columns(2)
        approved = approve.form_submit_button("Aprovar", type="primary", use_container_width=True)
        rejected = reject.form_submit_button("Rejeitar", use_container_width=True)
    if not (approved or rejected):
        return
    corrections = {
        key: (value.strip() or None)
        for key, value in edited.items()
        if value.strip() != _current_value(inv, key)
    }
    st.session_state["reviewer"] = reviewer
    try:
        result = client().review(
            inv["id"],
            "approve" if approved else "reject",
            corrections if approved else None,
            notes or None,
            reviewer or None,
        )
    except ApiError as exc:
        st.error(str(exc))
        return
    st.toast(f"Fatura #{inv['id']}: {status_label(result['status'])}")
    if "id" in st.query_params:
        del st.query_params["id"]  # move on to the next invoice in the queue
    st.rerun()


def render() -> None:
    st.title("Fila de revisão")
    queue = client().review_queue()
    requested = st.query_params.get("id")
    if not queue and not requested:
        st.success("Nada para rever. 🎉")
        return
    options = {item["id"]: item for item in queue}
    ids = list(options)
    index = 0
    if requested and requested.isdigit():
        if int(requested) not in options:
            ids.insert(0, int(requested))
        index = ids.index(int(requested))
    selected = st.selectbox(
        f"{len(queue)} fatura(s) por rever",
        ids,
        index=index,
        format_func=lambda i: (
            invoice_label(options[i]) + f" · {options[i]['failed_checks']} falha(s)"
            if i in options
            else f"#{i}"
        ),
    )
    if selected is None:
        return
    st.query_params["id"] = str(selected)
    try:
        render_invoice(client().invoice(int(selected)))
    except ApiError as exc:
        st.error(str(exc))
