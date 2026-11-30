"""
IKAWAL — Pemantauan Banduan Dagang & Sokongan Keputusan (Streamlit)
=====================================================================
Aplikasi Streamlit satu-fail untuk IKAWAL. Membaca dataset sebenar
`data/iringkawal_bpk2026.xlsx` dan menyediakan:
  - Dashboard (KPI + carta)
  - Reman Tracker (hari berbaki + status)
  - Keutamaan & Risiko (skor risiko v1 + cadangan tindakan)
  - Devin AI (ringkasan/soalan pantas)

Jalankan:
    streamlit run streamlit_app.py --server.address 0.0.0.0 --server.port 8501
"""
import os
import re
import datetime as dt

import pandas as pd
import numpy as np
import streamlit as st
import altair as alt

# ----------------------------------------------------------------------------
st.set_page_config(page_title="IKAWAL — Pemantauan Bandan Dagang", page_icon="🛂",
                   layout="wide", initial_sidebar_state="expanded")

NAVY = "#0B2545"; NAVY2 = "#123A6B"; GOLD = "#C5A880"; BG = "#EEF3F9"

st.markdown(f"""
<style>
  .stApp {{ background:{BG}; }}
  h1,h2,h3 {{ color:{NAVY}; font-family:'Plus Jakarta Sans','Inter',sans-serif; }}
  [data-testid="stMetricValue"] {{ color:{NAVY}; }}
  .ik-hero {{
    background:linear-gradient(120deg,{NAVY},{NAVY2});color:#fff;border-radius:16px;
    padding:22px 26px;border-top:4px solid {GOLD};margin-bottom:14px;
  }}
  .ik-hero .k {{ color:{GOLD};font-weight:800;letter-spacing:.2em;font-size:11px; }}
  .ik-hero h1 {{ color:#fff;font-size:26px;margin:6px 0 2px; }}
  .ik-hero p {{ color:#c6d6ea;font-size:13px;margin:0; }}
</style>
""", unsafe_allow_html=True)

HERE = os.path.dirname(os.path.abspath(__file__))
XLSX = os.path.join(HERE, "data", "iringkawal_bpk2026.xlsx")

AKTA_ORDER = ["Imigresen", "Dadah Berbahaya 1952", "Kanun Keseksaan", "Lain-lain", "ARJT", "Pertubuhan"]
AGE_ORDER = ["18-29", "30-44", "45-59", "60+"]


def akta_of(s):
    s = str(s).upper()
    if any(k in s for k in ("DADAH", "1952", "ADB", "SENJATA")): return "Dadah Berbahaya 1952"
    if "ARJT" in s: return "ARJT"
    if any(k in s for k in ("PERTUBUHAN", "PERSATUAN")): return "Pertubuhan"
    if any(k in s for k in ("KESEKSAAN", "PENAL", "KANUN")): return "Kanun Keseksaan"
    if any(k in s for k in ("IMIGRESEN", "IMM", "PASPORT", "PASPOT", "PLKS", "SEK")): return "Imigresen"
    return "Lain-lain"


def age_band(u):
    try:
        n = int(float(u))
    except Exception:
        return None
    return "18-29" if n < 30 else "30-44" if n < 45 else "45-59" if n < 60 else "60+"


def tindakan_kod(t):
    s = str(t).upper().strip()
    if not s: return "BELUM MUKTAMAD"
    if "UJIAN" in s or "DNA" in s or "RAYUAN" in s: return "BELUM MUKTAMAD"
    if "USIR" in s and "BLI" in s: return "USIR + BLI"
    if "USIR" in s and "RAI" in s: return "USIR + RAI"
    if "USIR" in s: return "USIR"
    if "BATAL" in s: return "BATAL PAS"
    if "BEBAS" in s and "AMARAN" in s: return "BEBAS DENGAN AMARAN"
    if "BEBAS" in s: return "BEBAS"
    return "LAIN"


@st.cache_data(show_spinner=False)
def load_data(path):
    df = pd.read_excel(path)
    df.columns = [str(c).strip().upper() for c in df.columns]

    def tostr(s):
        return s.astype("string").fillna("").astype(str).str.replace(r"\s+", " ", regex=True).str.strip()

    # normalkan semua lajur bukan-numerik kepada rentetan bersih (tangani lajur Arrow/string)
    for c in df.columns:
        if not pd.api.types.is_numeric_dtype(df[c]):
            df[c] = tostr(df[c])
    # buang baris kosong (tanpa NAMA & NO.REMAN)
    df = df[~(df.get("NAMA", "").eq("") & df.get("NO.REMAN", "").eq(""))].copy()
    df["masuk"] = pd.to_datetime(df["TARIKH MASUK"], format="%d.%m.%Y", errors="coerce")
    df["tamat"] = pd.to_datetime(df["TARIKH TAMAT REMAN"], format="%d.%m.%Y", errors="coerce")
    df["umur_n"] = pd.to_numeric(df["UMUR (THN)"], errors="coerce")
    df["akta"] = df["KESALAHAN"].map(akta_of)
    df["band"] = df["umur_n"].map(age_band)
    df["TINDAKAN_KOD"] = df["TINDAKAN"].map(tindakan_kod)
    df["warganegara"] = df["WARGANEGARA"].str.upper()
    df["depot"] = df["DEPOT"].str.upper()
    df["pegawai"] = df["NAMA PEGAWAI"].str.upper()
    df["bangsa"] = df["BANGSA"].str.upper()
    df["jantina"] = df["JANTINA"].str.upper().map(lambda x: "LELAKI" if x.startswith("L") else ("PEREMPUAN" if x.startswith("P") else x))
    today = pd.Timestamp(dt.date.today())
    df["hari_berbaki"] = (df["tamat"] - today).dt.days
    df["tempoh"] = (df["tamat"] - df["masuk"]).dt.days

    def status(r):
        if pd.isna(r["hari_berbaki"]): return "TIADA TARIKH"
        d = r["hari_berbaki"]
        if d < 0: return "TERTUNGGAK"
        if d == 0: return "TAMAT HARI INI"
        if d <= 3: return "TAMAT 3 HARI"
        return "AKTIF"
    df["status"] = df.apply(status, axis=1)

    def risk(r):
        s = 0; why = []
        final = r["TINDAKAN_KOD"] in ("USIR", "USIR + BLI", "USIR + RAI", "BEBAS", "BEBAS DENGAN AMARAN", "BATAL PAS")
        d = r["hari_berbaki"]
        if not pd.isna(d):
            if d <= 0 and not final: s += 40; why.append("Reman tamat/tertunggak, tindakan belum muktamad")
            elif d <= 3 and not final: s += 25; why.append("Reman tamat dalam 1-3 hari")
        if not final: s += 15; why.append("Tindakan belum muktamad")
        if not pd.isna(r["tempoh"]) and r["tempoh"] > 14: s += 10; why.append("Tempoh reman > 14 hari")
        cat = str(r.get("CATATAN", "")).upper()
        if "TANGKAP SEMULA" in cat or "TAHAN SEMULA" in cat: s += 10; why.append("Kes berulang")
        if not pd.isna(r["umur_n"]) and r["umur_n"] >= 60: s += 10; why.append("Umur 60+")
        if not str(r.get("NO.REMAN", "")).strip() or not str(r.get("FAIL", "")).strip(): s += 10; why.append("Jurang admin (No. Reman/FAIL)")
        return s, "; ".join(why)
    sc = df.apply(risk, axis=1)
    df["skor"] = [x[0] for x in sc]
    df["sebab"] = [x[1] for x in sc]
    df["label"] = pd.cut(df["skor"], bins=[-1, 14, 34, 59, 10**9], labels=["RENDAH", "SEDERHANA", "TINGGI", "KRITIKAL"]).astype(str)
    df["tidakan_cadangan"] = df["label"].map({
        "KRITIKAL": "Hari ini: rekod tindakan atau mohon lanjutan; eskalasi ke Ketua Depot.",
        "TINGGI": "Dalam 48 jam: sediakan draf lanjutan atau tutup langkah DNA/rayuan.",
        "SEDERHANA": "Minggu ini: betulkan jurang admin; sahkan pengaturan deportasi.",
        "RENDAH": "Pantau.",
    })
    return df


if not os.path.exists(XLSX):
    st.error(f"Fail data tidak dijumpai: {XLSX}")
    st.stop()

df_all = load_data(XLSX)

# ----------------------------------------------------------------------------
# HERO
st.markdown(f"""
<div class="ik-hero">
  <div class="k">IRINGKAWAL · JIM SABAH · BPK 2026</div>
  <h1>IKAWAL — Pemantauan Banduan Dagang &amp; Sokongan Keputusan</h1>
  <p>{len(df_all):,} rekod reman · {df_all['masuk'].min():%d/%m/%Y} – {df_all['masuk'].max():%d/%m/%Y} · Depot DIKK &amp; DIP</p>
</div>
""", unsafe_allow_html=True)

# ----------------------------------------------------------------------------
# SIDEBAR — PENAPIS
st.sidebar.header("Penapis")
def opts(col):
    return ["Semua"] + sorted([x for x in df_all[col].dropna().unique() if str(x).strip()])

f_depot = st.sidebar.selectbox("Depot", opts("depot"))
f_warga = st.sidebar.selectbox("Warganegara", opts("warganegara"))
f_akta = st.sidebar.selectbox("Akta", ["Semua"] + AKTA_ORDER)
f_jantina = st.sidebar.selectbox("Jantina", ["Semua", "LELAKI", "PEREMPUAN"])
f_tindakan = st.sidebar.selectbox("Tindakan", opts("TINDAKAN_KOD"))
f_pegawai = st.sidebar.selectbox("Pegawai", opts("pegawai"))
bulan_labels = ["Jan","Feb","Mac","Apr","Mei","Jun","Jul","Ogos","Sep","Okt","Nov","Dis"]
c1, c2 = st.sidebar.columns(2)
f_bulan_dari = c1.selectbox("Dari bulan", ["Semua"] + bulan_labels, index=0)
f_bulan_hingga = c2.selectbox("Hingga bulan", ["Semua"] + bulan_labels, index=0)

d = df_all.copy()
if f_depot != "Semua": d = d[d["depot"] == f_depot]
if f_warga != "Semua": d = d[d["warganegara"] == f_warga]
if f_akta != "Semua": d = d[d["akta"] == f_akta]
if f_jantina != "Semua": d = d[d["jantina"] == f_jantina]
if f_tindakan != "Semua": d = d[d["TINDAKAN_KOD"] == f_tindakan]
if f_pegawai != "Semua": d = d[d["pegawai"] == f_pegawai]
if f_bulan_dari != "Semua" or f_bulan_hingga != "Semua":
    lo = bulan_labels.index(f_bulan_dari) + 1 if f_bulan_dari != "Semua" else 1
    hi = bulan_labels.index(f_bulan_hingga) + 1 if f_bulan_hingga != "Semua" else 12
    m = d["masuk"].dt.month
    d = d[(m >= lo) & (m <= hi)]

st.sidebar.caption(f"{len(d):,} daripada {len(df_all):,} rekod dipilih")

# ----------------------------------------------------------------------------
tab_dash, tab_track, tab_risk, tab_devin, tab_docs = st.tabs(
    ["Dashboard", "Reman Tracker", "Keutamaan & Risiko", "Devin AI", "Dokumentasi TDD"])

def bar(df, col, n=None):
    vc = df[col].value_counts()
    if n: vc = vc.head(n)
    t = vc.rename_axis(col).reset_index(name="Bilangan")
    return alt.Chart(t).mark_bar(color=NAVY, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X(col + ":N", sort="-y", axis=alt.Axis(labelAngle=-30)),
        y="Bilangan:Q", tooltip=[col, "Bilangan"]).properties(height=280)

def hbar(df, col, n=10):
    vc = df[col].value_counts().head(n)
    t = vc.rename_axis(col).reset_index(name="Bilangan")
    return alt.Chart(t).mark_bar(color=NAVY2).encode(
        y=alt.Y(col + ":N", sort="-x"), x="Bilangan:Q", tooltip=[col, "Bilangan"]).properties(height=300)

# ============================ DASHBOARD =====================================
with tab_dash:
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Jumlah Reman", f"{len(d):,}")
    k2.metric("Reman Aktif", f"{(d['status']=='AKTIF').sum():,}")
    k3.metric("Tamat ≤ 3 hari", f"{d['status'].isin(['TAMAT 3 HARI','TAMAT HARI INI']).sum():,}")
    k4.metric("Tertunggak", f"{(d['status']=='TERTUNGGAK').sum():,}")
    k5.metric("Kadar USIR", f"{(d['TINDAKAN_KOD'].str.startswith('USIR')).mean()*100:.1f}%" if len(d) else "0%")

    r1a, r1b = st.columns(2)
    with r1a:
        st.subheader("Tahanan ikut Depot")
        st.altair_chart(bar(d, "depot"), width="stretch")
    with r1b:
        st.subheader("Tahanan ikut Warganegara")
        st.altair_chart(hbar(d, "warganegara", 8), width="stretch")

    r2a, r2b = st.columns(2)
    with r2a:
        st.subheader("Piramid Jantina × Kumpulan Umur")
        pyr = d.dropna(subset=["band"]).groupby(["band", "jantina"]).size().reset_index(name="Bilangan")
        ch = alt.Chart(pyr).mark_bar().encode(
            y=alt.Y("band:N", sort=AGE_ORDER), x=alt.X("Bilangan:Q"),
            color=alt.Color("jantina:N", scale=alt.Scale(domain=["LELAKI", "PEREMPUAN"], range=[NAVY, GOLD])),
            tooltip=["band", "jantina", "Bilangan"]).properties(height=260)
        st.altair_chart(ch, width="stretch")
    with r2b:
        st.subheader("Taburan Umur")
        ad = d.dropna(subset=["umur_n"])
        ad = ad[(ad["umur_n"] >= 18) & (ad["umur_n"] <= 70)]
        st.altair_chart(alt.Chart(ad).mark_bar(color=NAVY).encode(
            x=alt.X("umur_n:Q", bin=alt.Bin(step=5)), y="count():Q").properties(height=260), width="stretch")

    r3a, r3b = st.columns(2)
    with r3a:
        st.subheader("Pecahan Akta")
        st.altair_chart(hbar(d, "akta", 8), width="stretch")
    with r3b:
        st.subheader("Bangsa (10 teratas)")
        st.altair_chart(hbar(d, "bangsa", 10), width="stretch")

    st.subheader("Trend Kemasukan Mengikut Bulan")
    tr = d.dropna(subset=["masuk"]).copy()
    tr["bulan"] = tr["masuk"].dt.strftime("%Y-%m")
    tr = tr.groupby(["bulan", "depot"]).size().reset_index(name="Bilangan")
    st.altair_chart(alt.Chart(tr).mark_bar().encode(
        x=alt.X("bulan:N", axis=alt.Axis(labelAngle=-45)), y="Bilangan:Q",
        color=alt.Color("depot:N", scale=alt.Scale(range=[NAVY, GOLD])), tooltip=["bulan", "depot", "Bilangan"]
    ).properties(height=280), width="stretch")

    st.subheader("Akta × Kumpulan Umur (% dalam setiap akta)")
    h = d.dropna(subset=["band"]).groupby(["akta", "band"]).size().reset_index(name="n")
    tot = h.groupby("akta")["n"].transform("sum")
    h["pct"] = (h["n"] / tot * 100).round(0)
    st.altair_chart(alt.Chart(h).mark_rect().encode(
        x=alt.X("band:N", sort=AGE_ORDER), y=alt.Y("akta:N", sort=AKTA_ORDER),
        color=alt.Color("pct:Q", scale=alt.Scale(scheme="blues")),
        tooltip=["akta", "band", alt.Tooltip("pct:Q", title="%")]
    ).properties(height=240), width="stretch")

    st.subheader("Korelasi Beban Kes & Kualiti Data (pegawai)")
    pg = d[d["pegawai"].str.len() > 0].groupby("pegawai").agg(
        beban=("NO.REMAN", "size"),
        kualiti=("KESALAHAN", lambda s: round((1 - (s.eq("") | s.eq("nan")).mean()) * 100))).reset_index()
    ch = alt.Chart(pg).mark_circle(color=NAVY2, opacity=.7).encode(
        x=alt.X("beban:Q"), y=alt.Y("kualiti:Q", scale=alt.Scale(domain=[0, 100])),
        size=alt.Size("beban:Q", scale=alt.Scale(range=[40, 900])), tooltip=["pegawai", "beban", "kualiti"]
    ).properties(height=300)
    st.altair_chart(ch, width="stretch")

# ============================ TRACKER =======================================
with tab_track:
    st.subheader("Reman Tracker — disusun ikut hari berbaki")
    view = d[["NO.REMAN", "NAMA", "depot", "warganegara", "pegawai", "TARIKH MASUK",
              "TARIKH TAMAT REMAN", "hari_berbaki", "status", "skor", "label", "TINDAKAN_KOD"]].copy()
    view = view.sort_values(["hari_berbaki"], na_position="last")
    view = view.rename(columns={"hari_berbaki": "Hari Berbaki", "status": "Status",
                                "skor": "Skor", "label": "Label", "TINDAKAN_KOD": "Tindakan"})
    st.dataframe(view, width="stretch", height=520, hide_index=True)
    st.download_button("⬇ Muat turun CSV", view.to_csv(index=False).encode("utf-8"),
                       file_name="ikawal_reman_tracker.csv", mime="text/csv")

# ============================ RISK ==========================================
with tab_risk:
    st.subheader("Skor Risiko v1 — label keutamaan")
    counts = d["label"].value_counts().reindex(["KRITIKAL", "TINGGI", "SEDERHANA", "RENDAH"]).fillna(0).astype(int)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Kritikal (≥60)", f"{counts.get('KRITIKAL',0):,}")
    c2.metric("Tinggi (35–59)", f"{counts.get('TINGGI',0):,}")
    c3.metric("Sederhana (15–34)", f"{counts.get('SEDERHANA',0):,}")
    c4.metric("Rendah (<15)", f"{counts.get('RENDAH',0):,}")

    st.markdown("**Priority Worklist per pegawai** (bilangan Kritikal + Tinggi)")
    wl = d[d["label"].isin(["KRITIKAL", "TINGGI"]) & (d["pegawai"].str.len() > 0)]
    wl = wl.groupby("pegawai").size().reset_index(name="Kes keutamaan").sort_values("Kes keutamaan", ascending=False)
    st.dataframe(wl, width="stretch", height=280, hide_index=True)

    st.subheader("Senarai tindakan dicadangkan (Kritikal & Tinggi)")
    rec = d[d["label"].isin(["KRITIKAL", "TINGGI"])][["NO.REMAN", "NAMA", "pegawai", "hari_berbaki", "skor", "label", "sebab", "tidakan_cadangan"]]
    rec = rec.sort_values("skor", ascending=False).head(200)
    st.dataframe(rec, width="stretch", height=420, hide_index=True)
    st.download_button("⬇ Muat turun CSV", rec.to_csv(index=False).encode("utf-8"),
                       file_name="ikawal_priority.csv", mime="text/csv")

# ============================ DEVIN =========================================
with tab_devin:
    st.subheader("Devin — Pembantu Data (setempat)")
    st.caption("Jawapan dikira daripada data yang ditapis. Tiada data dihantar keluar.")
    if "devin_msgs" not in st.session_state:
        st.session_state.devin_msgs = [("devin", "Hai, saya Devin 👋 Tanya pasal jumlah reman, warganegara, depot, atau kes Kritikal.")]

    def devin_answer(q):
        ql = q.lower()
        if "kritikal" in ql:
            n = int((d["label"] == "KRITIKAL").sum()); return f"Ada **{n:,} kes Kritikal** dalam tapisan semasa."
        if "tertunggak" in ql:
            n = int((d["status"] == "TERTUNGGAK").sum()); return f"Ada **{n:,} reman tertunggak**."
        if "usir" in ql:
            r = (d["TINDAKAN_KOD"].str.startswith("USIR")).mean() * 100 if len(d) else 0; return f"Kadar USIR: **{r:.1f}%**."
        if "filipina" in ql:
            n = int((d["warganegara"] == "FILIPINA").sum()); return f"Warganegara Filipina: **{n:,}** kes."
        if "indonesia" in ql:
            n = int((d["warganegara"] == "INDONESIA").sum()); return f"Warganegara Indonesia: **{n:,}** kes."
        if any(k in ql for k in ("jumlah", "semua", "berapa orang", "keseluruhan")):
            return f"Jumlah reman (tapisan semasa): **{len(d):,}**."
        if "depot" in ql:
            vc = d["depot"].value_counts()
            if len(vc): return "Depot paling ramai: **%s** (%s)." % (vc.index[0], f"{vc.iloc[0]:,}")
            return "Tiada data depot."
        if "pegawai" in ql:
            vc = d["pegawai"].replace("", np.nan).value_counts()
            if len(vc): return "Pegawai paling banyak kes: **%s** (%s)." % (vc.index[0], f"{vc.iloc[0]:,}")
        return "Saya hanya boleh jawab ikut data dalam sistem ini. Cuba: “berapa jumlah reman?”, “berapa Kritikal?”, “kadar usir?”."

    for who, msg in st.session_state.devin_msgs:
        with st.chat_message("assistant" if who == "devin" else "user"):
            st.markdown(msg)
    q = st.chat_input("Tanya Devin...")
    if q:
        st.session_state.devin_msgs.append(("user", q))
        st.session_state.devin_msgs.append(("devin", devin_answer(q)))
        st.rerun()

# ============================ DOKUMENTASI TDD ===============================
with tab_docs:
    st.subheader("Dokumentasi — TDD IKAWAL")
    st.caption("Dokumen reka bentuk teknikal (kes penggunaan UC-1…UC-4 + saluran). Boleh dilihat atau dimuat turun.")
    docs_dir = os.path.join(HERE, "docs")
    md_path = os.path.join(docs_dir, "TDD_IKAWAL_USE_CASES.md")
    if os.path.exists(md_path):
        md = open(md_path, encoding="utf-8").read()
        c1, c2, c3 = st.columns([1, 1, 1])
        c1.download_button("⬇ TDD (Markdown)", md.encode("utf-8"),
                           file_name="TDD_IKAWAL_USE_CASES.md", mime="text/markdown", width="stretch")
        for col, fn, label in ((c2, "TDD_IKAWAL_USE_CASES.pdf", "⬇ TDD (PDF)"),
                               (c3, "TDD_IKAWAL.pdf", "⬇ TDD Seni Bina (PDF)")):
            fp = os.path.join(docs_dir, fn)
            if os.path.exists(fp):
                col.download_button(label, open(fp, "rb").read(), file_name=fn, mime="application/pdf", width="stretch")
        st.divider()
        md_clean = re.sub(r"```mermaid[\s\S]*?```", "> *(diagram Mermaid — sila lihat PDF atau slaid)*\n", md)
        st.markdown(md_clean)
    else:
        st.warning("Fail TDD tidak dijumpai dalam docs/.")

st.caption("IKAWAL · Streamlit · data: data/iringkawal_bpk2026.xlsx · Semua output AI adalah nasihat sahaja.")
