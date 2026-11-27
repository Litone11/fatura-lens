from __future__ import annotations

import streamlit as st

from ui.client import ApiError
from ui.common import STATUS_LABELS, client, eur, status_label
from ui.views.review import render_invoice


def render() -> None:
    st.title("Faturas")
    c1, c2, c3 = st.columns([2, 2, 1])
    statuses = c1.multiselect("Estado", list(STATUS_LABELS), format_func=lambda s: STATUS_LABELS[s])
    query = c2.text_input("Pesquisar (fornecedor, número, ficheiro)")
    c3.write("")
    if c3.button("Atualizar", use_container_width=True):
        st.rerun()

    data = client().invoices(status=statuses, q=query)
    st.caption(f"{data['total']} fatura(s)")
    rows = [
        {
            "#": i["id"],
            "Estado": status_label(i["status"]),
            "Fornecedor": i["supplier_name"] or i["supplier_nif"],
            "Número": i["doc_number"],
            "Data": i["issue_date"],
            "Total": eur(i["gross_total"]),
            "Falhas": i["failed_checks"],
            "Ficheiro": i["original_filename"],
        }
        for i in data["items"]
    ]
    event = st.dataframe(
        rows,
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="single-row",
    )

    with st.sidebar:
        st.markdown("**Exportar aprovadas**")
        lines = st.checkbox("Uma linha por artigo")
        try:
            st.download_button(
                "CSV", client().export("csv", lines=lines, sep=";"), "faturalens.csv", "text/csv"
            )
            st.download_button(
                "JSON", client().export("json"), "faturalens.json", "application/json"
            )
        except ApiError as exc:
            st.error(str(exc))

    selected_rows = event.selection.rows if event and event.selection else []
    if selected_rows:
        invoice_id = rows[selected_rows[0]]["#"]
        st.divider()
        inv = client().invoice(invoice_id)
        if inv["status"] in ("failed", "needs_review", "duplicate") and st.button("Reprocessar"):
            client().reprocess(invoice_id)
            st.rerun()
        render_invoice(inv)
