"""FaturaLens review UI (Streamlit). Talks to the API only: ``streamlit run ui/app.py``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import streamlit as st

from ui.client import ApiError
from ui.common import client
from ui.views import dashboard, invoices, review, upload

st.set_page_config(page_title="FaturaLens", page_icon="🧾", layout="wide")

try:
    client().health()
except (ApiError, httpx.HTTPError) as exc:
    st.error(f"API indisponível ({exc}). Verifique se o serviço `api` está a correr.")
    st.stop()

page = st.navigation(
    [
        st.Page(dashboard.render, title="Painel", icon="📊", url_path="painel", default=True),
        st.Page(review.render, title="Fila de revisão", icon="🔎", url_path="revisao"),
        st.Page(invoices.render, title="Faturas", icon="🧾", url_path="faturas"),
        st.Page(upload.render, title="Carregar", icon="⬆️", url_path="carregar"),
    ]
)
with st.sidebar:
    st.caption("FaturaLens · faturas validadas contra o QR code ATCUD")
page.run()
