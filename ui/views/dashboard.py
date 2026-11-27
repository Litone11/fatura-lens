from __future__ import annotations

import pandas as pd
import streamlit as st

from ui.common import STATUS_LABELS, client, eur, status_label


def render() -> None:
    st.title("Painel")
    stats = client().stats()
    by_status = stats["by_status"]
    cols = st.columns(5)
    cols[0].metric("Faturas", stats["total"])
    rate = stats["auto_approval_rate"]
    cols[1].metric("Auto-aprovação", "—" if rate is None else f"{rate:.0%}")
    cols[2].metric("Para revisão", by_status.get("needs_review", 0) + by_status.get("duplicate", 0))
    cols[3].metric("Custo LLM", f"$ {float(stats['total_llm_cost']):.2f}")
    avg = stats["avg_processing_ms"]
    cols[4].metric("Tempo médio", "—" if avg is None else f"{avg / 1000:.1f} s")

    if by_status:
        st.subheader("Por estado")
        frame = pd.DataFrame(
            {
                "Estado": [STATUS_LABELS.get(k, k) for k in by_status],
                "Faturas": list(by_status.values()),
            }
        ).set_index("Estado")
        st.bar_chart(frame, horizontal=True)

    st.subheader("Últimas faturas")
    items = client().invoices(limit=15)["items"]
    if not items:
        st.info("Ainda não há faturas. Comece por carregar algumas em **Carregar**.")
        return
    st.dataframe(
        [
            {
                "#": i["id"],
                "Estado": status_label(i["status"]),
                "Fornecedor": i["supplier_name"] or i["supplier_nif"],
                "Número": i["doc_number"],
                "Data": i["issue_date"],
                "Total": eur(i["gross_total"]),
                "Falhas": i["failed_checks"],
            }
            for i in items
        ],
        hide_index=True,
        use_container_width=True,
    )
