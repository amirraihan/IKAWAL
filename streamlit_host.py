"""
Hos Streamlit untuk app.html — paparkan app IKAWAL yang SAMA 100% (tanpa ubah).
Jalankan:
  python -m streamlit run streamlit_host.py --server.address 127.0.0.1 --server.port 8501
Kemudian buka: http://localhost:8501

Fail ini TIDAK mengubah app.html — ia hanya membenamkannya.
"""
import os
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="IRINGKAWAL BPK 2026", layout="wide", initial_sidebar_state="collapsed")

# sembunyikan cengkerang Streamlit supaya app.html kelihatan 100% sama
st.markdown("""<style>
  #MainMenu, header[data-testid="stHeader"], footer, [data-testid="stToolbar"],
  [data-testid="stDecoration"], [data-testid="stStatusWidget"] {display:none !important;}
  .block-container, [data-testid="stMainBlockContainer"] {padding:0 !important; max-width:100% !important;}
  .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {background:#F4F6F9 !important;}
  iframe[title="st.iframe"], iframe[title="streamlit_component"]{height:100vh !important; width:100% !important; display:block; border:0 !important;}
</style>""", unsafe_allow_html=True)

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "app.html")
with open(APP, encoding="utf-8") as f:
    html = f.read()

components.html(html, height=1200, scrolling=True)
