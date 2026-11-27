from __future__ import annotations

import streamlit as st

from ui.client import ApiError
from ui.common import client, status_label


def render() -> None:
    st.title("Carregar faturas")
    st.caption("PDF ou imagem (PNG, JPEG, TIFF). Cada fatura é processada em segundo plano.")
    files = st.file_uploader(
        "Faturas",
        type=["pdf", "png", "jpg", "jpeg", "tif", "tiff", "webp"],
        accept_multiple_files=True,
    )
    if files and st.button(f"Processar {len(files)} ficheiro(s)", type="primary"):
        try:
            results = client().upload([(f.name, f.getvalue()) for f in files])
        except ApiError as exc:
            st.error(f"Erro no envio: {exc}")
            return
        st.success("Enviado. O estado atualiza à medida que o worker processa cada fatura.")
        st.dataframe(
            [
                {
                    "#": r["id"],
                    "Ficheiro": r["filename"],
                    "Estado": status_label(r["status"]),
                    "Nota": "já carregada antes" if r["already_uploaded"] else "",
                }
                for r in results
            ],
            hide_index=True,
            use_container_width=True,
        )
