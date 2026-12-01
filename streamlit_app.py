"""
IKAWAL — Apps (Streamlit satu-fail)
====================================
Port penuh Apps IKAWAL ke Streamlit:
  1 Log masuk & peranan (ADMIN / PENYELIA / PEGAWAI)
  2 Dashboard
  3 Senarai Tahanan (+ Tambah/Kemaskini/Padam, Import Excel — ADMIN)
  4 Analitik Reman (carta)
  5 Laporan PDF (ikut penapis)
  6 Cetak Reman 35 (PDF Bahasa Inggeris — satu/banyak)
  7 Tetapan (No. Rujukan, Ketua Unit, Jawatan)
  8 Devin AI
  9 Dokumentasi TDD (kongsi .md/.pdf)

Data: SQLite (ikawal_app.db) — diisi kali pertama daripada data/iringkawal_bpk2026.xlsx.
Jalankan:  streamlit run streamlit_app.py --server.address 0.0.0.0 --server.port 8501
"""
import os
import io
import re
import sqlite3
import datetime as dt

import pandas as pd
import numpy as np
import streamlit as st
import altair as alt

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# ----------------------------------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
XLSX = os.path.join(HERE, "data", "iringkawal_bpk2026.xlsx")
DB = os.path.join(HERE, "ikawal_app.db")

COLS = ["TARIKH MASUK", "TARIKH TAMAT REMAN", "NAMA", "JANTINA", "UMUR (THN)", "BANGSA",
        "WARGANEGARA", "NO.REMAN", "DOKUMEN", "NAMA PEGAWAI", "NOMBOR FAIL", "DEPOT",
        "TINDAKAN", "KESALAHAN", "CATATAN"]

AKTA_ORDER = ["Imigresen", "Dadah Berbahaya 1952", "Kanun Keseksaan", "Lain-lain", "ARJT", "Pertubuhan"]
AGE_ORDER = ["18-29", "30-44", "45-59", "60+"]
NAVY = "#0B2545"; NAVY2 = "#123A6B"; GOLD = "#C5A880"

DEFAULT_SETTINGS = {
    "ref": "IM.101/S-E/IK/803/4",
    "nama": "MOHD SHAH REZZA BIN ARDIANSHAH",
    "jawatan": "Deputy Assistant Director Of Immigration, Immigration Malaysia State Of Sabah",
}

# font Arial untuk PDF
try:
    pdfmetrics.registerFont(TTFont("Arial", r"C:\Windows\Fonts\arial.ttf"))
    pdfmetrics.registerFont(TTFont("Arial-Bold", r"C:\Windows\Fonts\arialbd.ttf"))
    FONT = "Arial"; FONT_B = "Arial-Bold"
except Exception:
    FONT = "Helvetica"; FONT_B = "Helvetica-Bold"

st.set_page_config(page_title="IKAWAL — Apps", page_icon="🛂", layout="wide", initial_sidebar_state="expanded")
st.markdown(f"""<style>
  .stApp{{background:#EEF3F9;}} h1,h2,h3{{color:{NAVY};}}
  [data-testid="stMetricValue"]{{color:{NAVY};}}
  .ik-hero{{background:linear-gradient(120deg,{NAVY},{NAVY2});color:#fff;border-radius:16px;padding:20px 24px;border-top:4px solid {GOLD};margin-bottom:12px}}
  .ik-hero .k{{color:{GOLD};font-weight:800;letter-spacing:.2em;font-size:11px}}
  .ik-hero h1{{color:#fff;font-size:24px;margin:6px 0 2px}} .ik-hero p{{color:#c6d6ea;font-size:13px;margin:0}}
</style>""", unsafe_allow_html=True)

# ============================================================================
#  DB
# ============================================================================
def db():
    c = sqlite3.connect(DB, check_same_thread=False)
    c.execute("""CREATE TABLE IF NOT EXISTS records(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tarikh_masuk TEXT, tarikh_tamat TEXT, nama TEXT, jantina TEXT, umur TEXT, bangsa TEXT,
        warganegara TEXT, no_reman TEXT, dokumen TEXT, pegawai TEXT, nombor_fail TEXT,
        depot TEXT, tindakan TEXT, kesalahan TEXT, catatan TEXT)""")
    c.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
    return c


def seed_if_empty(conn):
    n = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    if n: return
    if not os.path.exists(XLSX): return
    df = pd.read_excel(XLSX)
    df.columns = [str(c).strip().upper() for c in df.columns]
    rows = []
    for _, r in df.iterrows():
        rows.append(tuple("" if pd.isna(r.get(k)) else str(r.get(k)).strip() for k in COLS))
    conn.executemany(f"INSERT INTO records({','.join(['tarikh_masuk','tarikh_tamat','nama','jantina','umur','bangsa','warganegara','no_reman','dokumen','pegawai','nombor_fail','depot','tindakan','kesalahan','catatan'])}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()


def load_records(conn):
    df = pd.read_sql_query("SELECT * FROM records", conn)
    df.columns = [c.lower() for c in df.columns]
    return df


def get_settings(conn):
    s = dict(DEFAULT_SETTINGS)
    for k, v in conn.execute("SELECT key,value FROM settings"):
        s[k] = v
    return s


def save_settings(conn, d):
    for k, v in d.items():
        conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    conn.commit()


conn = db(); seed_if_empty(conn)

# ============================================================================
#  helpers
# ============================================================================
def U(v): return re.sub(r"\s+", " ", str(v if v is not None else "")).strip().upper()


def akta_of(s):
    s = U(s)
    if any(k in s for k in ("DADAH", "1952", "ADB", "SENJATA")): return "Dadah Berbahaya 1952"
    if "ARJT" in s: return "ARJT"
    if any(k in s for k in ("PERTUBUHAN", "PERSATUAN")): return "Pertubuhan"
    if any(k in s for k in ("KESEKSAAN", "PENAL", "KANUN")): return "Kanun Keseksaan"
    if any(k in s for k in ("IMIGRESEN", "IMM", "PASPORT", "PASPOT", "PLKS", "SEK")): return "Imigresen"
    return "Lain-lain"


def age_band(u):
    try: n = int(float(u))
    except Exception: return None
    return "18-29" if n < 30 else "30-44" if n < 45 else "45-59" if n < 60 else "60+"


def tkod(t):
    s = U(t)
    if not s: return "BELUM MUKTAMAD"
    if any(k in s for k in ("UJIAN", "DNA", "RAYUAN")): return "BELUM MUKTAMAD"
    if "USIR" in s and "BLI" in s: return "USIR + BLI"
    if "USIR" in s and "RAI" in s: return "USIR + RAI"
    if "USIR" in s: return "USIR"
    if "BATAL" in s: return "BATAL PAS"
    if "BEBAS" in s and "AMARAN" in s: return "BEBAS DENGAN AMARAN"
    if "BEBAS" in s: return "BEBAS"
    return "LAIN"


def nationality_en(v):
    m = {"FILIPINA": "PHILIPPINES", "FILIPINO": "PHILIPPINES", "CHINA": "CHINA", "CINA": "CHINA",
         "INDONESIA": "INDONESIA", "VIETNAM": "VIETNAM", "PAKISTAN": "PAKISTAN", "TAIWAN": "TAIWAN",
         "STATELESS": "STATELESS", "INDIA": "INDIA", "THAILAND": "THAILAND", "MYANMAR": "MYANMAR"}
    u = U(v); return m.get(u, u or "-")


def jantina_en(v):
    u = U(v)
    return "MALE" if u.startswith("L") else "FEMALE" if u.startswith("P") else (u or "-")


def passport_of(rec):
    d = U(rec.get("dokumen", ""))
    return "NIL" if (not d or d in ("NIL", "TIADA", "TIADA DOKUMEN", "-", "N/A", "NA")) else d


def ordinal(n):
    s = ["th", "st", "nd", "rd"]; v = n % 100
    return f"{n}{s[(v-20)%10] or s[v] or s[0]}"


MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def english_date(d): return f"{ordinal(d.day)} {MONTHS_EN[d.month-1]} {d.year}"


def build_ref(rec, s):
    pre = (s.get("ref") or "IM.101/S-E/IK/803/4").strip()
    nf = U(rec.get("nombor_fail", ""))
    if not nf: return f"{pre}(){dt.date.today().year}"
    if nf.isdigit(): nf = f"({nf}){dt.date.today().year}"
    elif re.fullmatch(r"\(\d+\)", nf): nf = nf + str(dt.date.today().year)
    elif not nf.startswith("("): nf = f"({nf})"
    return pre + nf


def derive(raw):
    df = raw.copy()
    for c in ["nama", "bangsa", "warganegara", "depot", "pegawai", "tindakan", "kesalahan", "catatan",
              "jantina", "no_reman", "nombor_fail", "dokumen", "tarikh_masuk", "tarikh_tamat", "umur"]:
        if c in df: df[c] = df[c].astype("string").fillna("").astype(str)
    df["masuk"] = pd.to_datetime(df["tarikh_masuk"], format="%d.%m.%Y", errors="coerce")
    df["tamat"] = pd.to_datetime(df["tarikh_tamat"], format="%d.%m.%Y", errors="coerce")
    df["umur_n"] = pd.to_numeric(df["umur"], errors="coerce")
    df["akta"] = df["kesalahan"].map(akta_of)
    df["band"] = df["umur_n"].map(age_band)
    df["TKOD"] = df["tindakan"].map(tkod)
    df["warga"] = df["warganegara"].map(U)
    df["depotU"] = df["depot"].map(U)
    df["pegawaiU"] = df["pegawai"].map(U)
    df["bangsaU"] = df["bangsa"].map(U)
    df["jantinaU"] = df["jantina"].map(lambda x: "LELAKI" if U(x).startswith("L") else ("PEREMPUAN" if U(x).startswith("P") else U(x)))
    today = pd.Timestamp(dt.date.today())
    df["hari_berbaki"] = (df["tamat"] - today).dt.days
    df["tempoh"] = (df["tamat"] - df["masuk"]).dt.days

    def stt(r):
        d = r["hari_berbaki"]
        if pd.isna(d): return "TIADA TARIKH"
        if d < 0: return "TERTUNGGAK"
        if d == 0: return "TAMAT HARI INI"
        if d <= 3: return "TAMAT 3 HARI"
        return "AKTIF"
    df["status"] = df.apply(stt, axis=1)

    def risk(r):
        sc = 0; why = []
        final = r["TKOD"] in ("USIR", "USIR + BLI", "USIR + RAI", "BEBAS", "BEBAS DENGAN AMARAN", "BATAL PAS")
        d = r["hari_berbaki"]
        if not pd.isna(d):
            if d <= 0 and not final: sc += 40; why.append("Reman tamat/tertunggak")
            elif d <= 3 and not final: sc += 25; why.append("Reman tamat 1-3 hari")
        if not final: sc += 15; why.append("Tindakan belum muktamad")
        if not pd.isna(r["tempoh"]) and r["tempoh"] > 14: sc += 10; why.append("Tempoh > 14 hari")
        cat = U(r["catatan"])
        if "TANGKAP SEMULA" in cat or "TAHAN SEMULA" in cat: sc += 10; why.append("Kes berulang")
        if not pd.isna(r["umur_n"]) and r["umur_n"] >= 60: sc += 10; why.append("Umur 60+")
        if not U(r["no_reman"]) or not U(r["nombor_fail"]): sc += 10; why.append("Jurang admin")
        return sc, "; ".join(why)
    rr = df.apply(risk, axis=1)
    df["skor"] = [x[0] for x in rr]; df["sebab"] = [x[1] for x in rr]
    df["label"] = pd.cut(df["skor"], [-1, 14, 34, 59, 10**9], labels=["RENDAH", "SEDERHANA", "TINGGI", "KRITIKAL"]).astype(str)
    return df

# ============================================================================
#  LOGIN / ROLES
# ============================================================================
if "auth" not in st.session_state: st.session_state.auth = None

def login():
    st.markdown(f"""<div class="ik-hero"><div class="k">SISTEM PENGURUSAN TAHANAN</div>
      <h1>IKAWAL — Pemantauan Banduan Dagang &amp; Sokongan Keputusan</h1>
      <p>JIM Sabah · BPK 2026</p></div>""", unsafe_allow_html=True)
    st.subheader("Log Masuk")
    with st.form("login"):
        role = st.selectbox("Peranan", ["ADMIN", "PENYELIA", "PEGAWAI"])
        name = st.text_input("Nama", placeholder="cth: ADMIN / PENYELIA / PI YUSUF")
        ok = st.form_submit_button("Masuk", type="primary")
    if ok:
        if not name.strip():
            st.error("Sila taip nama.")
        else:
            st.session_state.auth = {"role": role, "name": name.strip().upper()}
            st.rerun()

if not st.session_state.auth:
    login(); st.stop()

auth = st.session_state.auth
ROLE, USER = auth["role"], auth["name"]
is_admin = ROLE == "ADMIN"

def scoped(df):
    if ROLE == "PEGAWAI":
        return df[df["pegawaiU"] == USER]
    return df

# ============================================================================
#  PDF builders
# ============================================================================
def _styles():
    body = ParagraphStyle("body", fontName=FONT, fontSize=11.5, leading=14.6, alignment=TA_JUSTIFY)
    left = ParagraphStyle("left", parent=body, alignment=TA_LEFT)
    center = ParagraphStyle("c", parent=body, alignment=TA_CENTER, fontName=FONT_B)
    h1 = ParagraphStyle("h1", fontName=FONT_B, fontSize=16, textColor=colors.HexColor(NAVY), spaceAfter=6)
    h2 = ParagraphStyle("h2", fontName=FONT_B, fontSize=12, textColor=colors.HexColor(NAVY), spaceBefore=8, spaceAfter=4)
    small = ParagraphStyle("s", fontName=FONT, fontSize=9, textColor=colors.HexColor("#5F7389"))
    return dict(body=body, left=left, center=center, h1=h1, h2=h2, small=small)


def reman35_pdf(records, s):
    S = _styles(); buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=17.5*mm, rightMargin=11.2*mm,
                            topMargin=12*mm, bottomMargin=14*mm, title="Reman 35")
    story = []
    for i, rec in enumerate(records):
        if i: story.append(PageBreak())
        person = f"<b>{U(rec['nama']) or '-'}</b> / {U(rec['bangsa']) or '-'} - {nationality_en(rec['warganegara'])} / {jantina_en(rec['jantina'])} / {U(rec['umur']) or '-'} YEARS OLD"
        reman = U(rec["no_reman"]) or "-"
        warga = nationality_en(rec["warganegara"]); pasport = passport_of(rec)
        ketua = s["nama"]; tanggal = english_date(dt.date.today())
        sp = lambda n: Spacer(1, n)
        story += [
            Paragraph(build_ref(rec, s), S["left"]), sp(10),
            Paragraph("FEDERATION OF MALAYSIA", S["center"]),
            Paragraph("NOTICE", S["center"]),
            Paragraph("SECTION 35 IMMIGRATION ACT 1959/63", S["center"]), sp(12),
            Paragraph(f"TO: {person}", S["left"]),
            Paragraph(f"REMAND NUMBER: <b>{reman}</b>", S["left"]),
            Paragraph(f"Holder of {warga} Passport No. : <b>{pasport}</b>", S["left"]), sp(10),
            Paragraph("WHEREAS an arrest report was made againts you, a person reasonably believed to be a person liable to removal from Malaysia under Section 35 of the Immigration Act 1959/63.", S["body"]), sp(8),
            Paragraph("And WHEREAS your detention is considered necessary until a decision as to whether an order for your removal should be made.", S["body"]), sp(8),
            Paragraph(f"Now THEREFORE, I, <b>{ketua}</b> (Deputy Assistant Director Of Immigration, Immigration Malaysia State Of Sabah) by virtue of the power of the Director General Of Immigration vested on me under paragraph 3(3)(b) of the Immigration Act 1959/63 (Act 155), do hereby order that you be detained under section 35 of the Immigration Act 1959/63 (Act 155) at Immigration Depot / Prison in Malaysia.", S["body"]),
            Paragraph(f"Dated in Immigration Depot / Prison Malaysia this: <b>{tanggal}</b>", S["left"]), sp(26),
            Paragraph(".", S["left"]),
            Paragraph(f"({ketua})", S["left"]),
            Paragraph("Deputy Assistant Director Of Immigration", S["left"]),
            Paragraph("Immigration Malaysia State Of Sabah.", S["left"]), sp(22),
            Paragraph("To: Officer In Charge", S["left"]),
            Paragraph("Immigration Depot / Prison in Malaysia", S["left"]),
            Paragraph("Pursuant to the provisions of the above order you are hereby required to received into custody and detain the said", S["body"]),
            Paragraph(person, S["left"]),
            Paragraph(f"REMAND NUMBER: <b>{reman}</b>", S["left"]),
            Paragraph(f"Holder of {warga} Passport No. : <b>{pasport}</b>", S["left"]), sp(8),
            Paragraph("until the decision as to whether an order for his/her removal has been made.", S["body"]),
            Paragraph(f"Dated in Immigration Depot / Prison Malaysia this: <b>{tanggal}</b>", S["left"]), sp(26),
            Paragraph(".", S["left"]),
            Paragraph(f"({ketua})", S["left"]),
            Paragraph("Deputy Assistant Director Of Immigration", S["left"]),
            Paragraph("Immigration Malaysia State Of Sabah.", S["left"]),
        ]
    doc.build(story)
    return buf.getvalue()


def laporan_pdf(df, filters_label, opts):
    S = _styles(); buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15*mm, rightMargin=15*mm, topMargin=14*mm, bottomMargin=14*mm, title="Laporan IKAWAL")
    n = len(df)
    story = [Paragraph("IKAWAL — Laporan Tahanan / Reman", S["h1"]),
             Paragraph(f"Penapis: {filters_label}", S["small"]),
             Paragraph(f"Dijana: {english_date(dt.date.today())} · Jumlah dijumpai: {n:,}", S["small"]), Spacer(1, 10)]
    if opts.get("kpi"):
        story.append(Paragraph("Ringkasan KPI", S["h2"]))
        bebas = int((df["TKOD"] == "BEBAS").sum())
        usir = int(df["TKOD"].str.startswith("USIR").sum())
        hampir = int(df["status"].isin(["TAMAT 3 HARI", "TAMAT HARI INI"]).sum())
        story.append(Paragraph(f"Jumlah Tahanan: <b>{n:,}</b> · USIR: <b>{usir:,}</b> · Bebas: <b>{bebas:,}</b> · Reman tamat ≤3 hari: <b>{hampir:,}</b>", S["body"]))
        w = df["warga"].value_counts().head(5)
        if len(w):
            story.append(Paragraph("Warganegara teratas: " + ", ".join(f"{k} ({v:,})" for k, v in w.items()), S["body"]))
    if opts.get("tindakan"):
        story.append(Paragraph("Pecahan Tindakan (Tindakan Penuh)", S["h2"]))
        t = df["TKOD"].value_counts()
        for k, v in t.items():
            story.append(Paragraph(f"{k}: <b>{v:,}</b> ({v/n*100:.1f}%)", S["body"]))
    if opts.get("depot"):
        story.append(Paragraph("Pecahan Depot", S["h2"]))
        for k, v in df["depotU"].value_counts().items():
            story.append(Paragraph(f"{k}: <b>{v:,}</b> ({v/n*100:.1f}%)", S["body"]))
    if opts.get("senarai"):
        story.append(Paragraph("Senarai Tahanan", S["h2"]))
        cols = ["nama", "no_reman", "nombor_fail", "warga", "depotU", "tarikh_masuk", "tarikh_tamat", "TKOD", "status", "skor", "label"]
        head = ["NAMA", "NO.REMAN", "N FAIL", "WARGA", "DEPOT", "MASUK", "TAMAT", "TINDAKAN", "STATUS", "SKOR", "LABEL"]
        rows = [head] + [["" if pd.isna(x) else str(x) for x in r] for r in df[cols].head(300).itertuples(index=False)]
        tbl = Table(rows, repeatRows=1, colWidths=[38*mm, 20*mm, 16*mm, 18*mm, 20*mm, 17*mm, 17*mm, 20*mm, 20*mm, 10*mm, 14*mm])
        tbl.setStyle(TableStyle([("FONT", (0, 0), (-1, 0), FONT_B, 7), ("FONT", (0, 1), (-1, -1), FONT, 6.6),
                                 ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(NAVY)), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                                 ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#DCE5F0")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(tbl)
        if n > 300: story.append(Spacer(1, 6)); story.append(Paragraph(f"… dan {n-300:,} rekod lagi (lihat CSV).", S["small"]))
    doc.build(story)
    return buf.getvalue()

# ============================================================================
#  SIDEBAR
# ============================================================================
st.sidebar.markdown(f"**{USER}**  \n`{ROLE}`")
if st.sidebar.button("Log keluar", width="stretch"):
    st.session_state.auth = None; st.rerun()
NAV = ["Dashboard", "Senarai Tahanan", "Analitik Reman", "Laporan PDF", "Cetak Reman 35", "Tetapan", "Devin AI", "Dokumentasi TDD"]
if not is_admin and "Tetapan" in NAV: NAV.remove("Tetapan")
page = st.sidebar.radio("Menu", NAV)

settings = get_settings(conn)
records = load_records(conn)
dall = derive(records)
dd = scoped(dall)

# penapis sepunya
st.sidebar.divider(); st.sidebar.caption("Penapis")
def OPT(series): return ["Semua"] + sorted([x for x in series.dropna().unique() if str(x).strip()])
f_depot = st.sidebar.selectbox("Depot", OPT(dd["depotU"]))
f_warga = st.sidebar.selectbox("Warganegara", OPT(dd["warga"]))
f_akta = st.sidebar.selectbox("Akta", ["Semua"] + AKTA_ORDER)
f_jant = st.sidebar.selectbox("Jantina", ["Semua", "LELAKI", "PEREMPUAN"])
f_tind = st.sidebar.selectbox("Tindakan", OPT(dd["TKOD"]))
f_peg = st.sidebar.selectbox("Pegawai", OPT(dd["pegawaiU"]))
bl = ["Jan","Feb","Mac","Apr","Mei","Jun","Jul","Ogos","Sep","Okt","Nov","Dis"]
c1, c2 = st.sidebar.columns(2)
fb1 = c1.selectbox("Dari bln", ["Semua"] + bl); fb2 = c2.selectbox("Hingga bln", ["Semua"] + bl)

d = dd.copy()
if f_depot != "Semua": d = d[d["depotU"] == f_depot]
if f_warga != "Semua": d = d[d["warga"] == f_warga]
if f_akta != "Semua": d = d[d["akta"] == f_akta]
if f_jant != "Semua": d = d[d["jantinaU"] == f_jant]
if f_tind != "Semua": d = d[d["TKOD"] == f_tind]
if f_peg != "Semua": d = d[d["pegawaiU"] == f_peg]
if fb1 != "Semua" or fb2 != "Semua":
    lo = bl.index(fb1) + 1 if fb1 != "Semua" else 1; hi = bl.index(fb2) + 1 if fb2 != "Semua" else 12
    d = d[(d["masuk"].dt.month >= lo) & (d["masuk"].dt.month <= hi)]
FILT = f"Depot={f_depot}; Warga={f_warga}; Akta={f_akta}; Jantina={f_jant}; Tindakan={f_tind}; Pegawai={f_peg}; Bulan={fb1}-{fb2}"
st.sidebar.caption(f"{len(d):,} / {len(dd):,} rekod")

st.markdown(f"""<div class="ik-hero"><div class="k">IRINGKAWAL · JIM SABAH · BPK 2026</div>
  <h1>IKAWAL — {page}</h1><p>{len(dd):,} rekod · {USER} ({ROLE})</p></div>""", unsafe_allow_html=True)

def bar(df, col, n=None, color=NAVY):
    vc = df[col].value_counts();  vc = vc.head(n) if n else vc
    t = vc.rename_axis(col).reset_index(name="Bilangan")
    return alt.Chart(t).mark_bar(color=color).encode(x=alt.X(col + ":N", sort="-y", axis=alt.Axis(labelAngle=-30)), y="Bilangan:Q", tooltip=[col, "Bilangan"]).properties(height=280)

def hbar(df, col, n=10, color=NAVY2):
    vc = df[col].value_counts().head(n); t = vc.rename_axis(col).reset_index(name="Bilangan")
    return alt.Chart(t).mark_bar(color=color).encode(y=alt.Y(col + ":N", sort="-x"), x="Bilangan:Q", tooltip=[col, "Bilangan"]).properties(height=300)

# ============================================================================
#  PAGE: Dashboard
# ============================================================================
if page == "Dashboard":
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Jumlah Reman", f"{len(d):,}")
    k2.metric("Reman Aktif", f"{(d['status']=='AKTIF').sum():,}")
    k3.metric("Tamat ≤3 hari", f"{d['status'].isin(['TAMAT 3 HARI','TAMAT HARI INI']).sum():,}")
    k4.metric("Tertunggak", f"{(d['status']=='TERTUNGGAK').sum():,}")
    k5.metric("Kadar USIR", f"{d['TKOD'].str.startswith('USIR').mean()*100:.1f}%" if len(d) else "0%")
    a, b = st.columns(2)
    a.subheader("Tahanan ikut Depot"); a.altair_chart(hbar(d, "depotU", 6), width="stretch")
    b.subheader("Tahanan ikut Warganegara"); b.altair_chart(hbar(d, "warga", 8), width="stretch")
    c, e = st.columns(2)
    c.subheader("Piramid Jantina × Umur")
    pyr = d.dropna(subset=["band"]).groupby(["band", "jantinaU"]).size().reset_index(name="Bilangan")
    c.altair_chart(alt.Chart(pyr).mark_bar().encode(y=alt.Y("band:N", sort=AGE_ORDER), x="Bilangan:Q",
        color=alt.Color("jantinaU:N", scale=alt.Scale(domain=["LELAKI","PEREMPUAN"], range=[NAVY,GOLD])), tooltip=["band","jantinaU","Bilangan"]).properties(height=260), width="stretch")
    e.subheader("Taburan Umur")
    ad = d.dropna(subset=["umur_n"]); ad = ad[(ad["umur_n"]>=18)&(ad["umur_n"]<=70)]
    e.altair_chart(alt.Chart(ad).mark_bar(color=NAVY).encode(x=alt.X("umur_n:Q", bin=alt.Bin(step=5)), y="count():Q").properties(height=260), width="stretch")
    g, h = st.columns(2)
    g.subheader("Pecahan Akta"); g.altair_chart(hbar(d, "akta", 8), width="stretch")
    h.subheader("Bangsa (10 teratas)"); h.altair_chart(hbar(d, "bangsaU", 10), width="stretch")
    st.subheader("Trend Kemasukan Mengikut Bulan")
    tr = d.dropna(subset=["masuk"]).copy(); tr["bulan"] = tr["masuk"].dt.strftime("%Y-%m")
    tr = tr.groupby(["bulan","depotU"]).size().reset_index(name="Bilangan")
    st.altair_chart(alt.Chart(tr).mark_bar().encode(x=alt.X("bulan:N", axis=alt.Axis(labelAngle=-45)), y="Bilangan:Q", color=alt.Color("depotU:N", scale=alt.Scale(range=[NAVY,GOLD]))).properties(height=280), width="stretch")

# ============================================================================
#  PAGE: Senarai Tahanan (+ CRUD)
# ============================================================================
elif page == "Senarai Tahanan":
    st.subheader(f"Senarai Tahanan — {len(d):,} rekod")
    view = d[["nama","no_reman","nombor_fail","warga","bangsaU","jantinaU","umur","depotU","tarikh_masuk","tarikh_tamat","TKOD","status","skor","label"]].rename(columns={
        "nama":"NAMA","no_reman":"NO.REMAN","nombor_fail":"N.FAIL","warga":"WARGA","bangsaU":"BANGSA","jantinaU":"JANTINA","umur":"UMUR","depotU":"DEPOT","tarikh_masuk":"MASUK","tarikh_tamat":"TAMAT","TKOD":"TINDAKAN","status":"STATUS","skor":"SKOR","label":"LABEL"})
    st.dataframe(view, width="stretch", height=460, hide_index=True)
    st.download_button("⬇ Muat turun CSV", view.to_csv(index=False).encode("utf-8"), "ikawal_senarai.csv", "text/csv")

    if is_admin:
        st.divider(); st.subheader("Urus Rekod (ADMIN)")
        t1, t2, t3, t4 = st.tabs(["Tambah", "Kemaskini", "Padam", "Import Excel"])

        def fields(prefix, rec=None):
            rec = rec or {}
            c1, c2, c3 = st.columns(3)
            nama = c1.text_input("Nama Penuh", (rec.get("nama") or ""), key=prefix+"nama")
            jant = c2.selectbox("Jantina", ["LELAKI","PEREMPUAN"], index=(0 if U(rec.get("jantina","")).startswith("L") or not rec.get("jantina") else 1), key=prefix+"j")
            umur = c3.text_input("Umur", (rec.get("umur") or ""), key=prefix+"u")
            bangsa = c1.text_input("Bangsa", (rec.get("bangsa") or ""), key=prefix+"b")
            warga = c2.text_input("Warganegara", (rec.get("warganegara") or ""), key=prefix+"w")
            dok = c3.text_input("Dokumen / Passport", (rec.get("dokumen") or ""), key=prefix+"d")
            reman = c1.text_input("No. Reman", (rec.get("no_reman") or ""), key=prefix+"r")
            fail = c2.text_input("Nombor Fail", (rec.get("nombor_fail") or ""), key=prefix+"f")
            depot = c3.selectbox("Depot", ["KOTA KINABALU","PAPAR"], index=(0 if U(rec.get("depot","")).startswith("K") or not rec.get("depot") else 1), key=prefix+"dp")
            tind = c1.text_input("Tindakan", (rec.get("tindakan") or ""), key=prefix+"t")
            peg = c2.text_input("Nama Pegawai", (rec.get("pegawai") or ""), key=prefix+"p")
            tmasuk = c3.text_input("Tarikh Masuk (DD.MM.YYYY)", (rec.get("tarikh_masuk") or ""), key=prefix+"tm")
            ttamat = c1.text_input("Tarikh Tamat (DD.MM.YYYY)", (rec.get("tarikh_tamat") or ""), key=prefix+"tt")
            kes = c2.text_input("Kesalahan", (rec.get("kesalahan") or ""), key=prefix+"k")
            cat = c3.text_input("Catatan", (rec.get("catatan") or ""), key=prefix+"c")
            return dict(tarikh_masuk=tmasuk, tarikh_tamat=ttamat, nama=nama, jantina=jant, umur=umur, bangsa=bangsa,
                        warganegara=warga, no_reman=reman, dokumen=dok, pegawai=peg, nombor_fail=fail,
                        depot=depot, tindakan=tind, kesalahan=kes, catatan=cat)

        with t1:
            with st.form("add"):
                vals = fields("a")
                if st.form_submit_button("Simpan Tahanan", type="primary"):
                    if not vals["nama"].strip(): st.error("Nama wajib.")
                    else:
                        conn.execute(f"INSERT INTO records({','.join(vals.keys())}) VALUES({','.join(['?']*len(vals))})", tuple(vals.values()))
                        conn.commit(); st.success("Rekod disimpan."); st.rerun()
        with t2:
            pick = st.selectbox("Pilih rekod", records["id"].tolist(), format_func=lambda i: f"{i} · " + U(records.loc[records['id']==i,'nama'].iloc[0]) if len(records.loc[records['id']==i]) else str(i))
            cur = records.loc[records["id"] == pick].to_dict("records")
            cur = cur[0] if cur else {}
            with st.form("edit"):
                vals = fields("e", cur)
                if st.form_submit_button("Kemaskini"):
                    sets = ", ".join(f"{k}=?" for k in vals)
                    conn.execute(f"UPDATE records SET {sets} WHERE id=?", tuple(vals.values()) + (pick,)); conn.commit()
                    st.success("Dikemaskini."); st.rerun()
        with t3:
            pickd = st.selectbox("Pilih rekod untuk padam", records["id"].tolist(), format_func=lambda i: f"{i} · " + U(records.loc[records['id']==i,'nama'].iloc[0]))
            nm = U(records.loc[records['id']==pickd,'nama'].iloc[0]) if len(records.loc[records['id']==pickd]) else ""
            ok = st.checkbox(f"Saya pasti mahu padam: {nm}")
            if st.button("Padam", type="primary", disabled=not ok):
                conn.execute("DELETE FROM records WHERE id=?", (pickd,)); conn.commit(); st.warning("Dipadam."); st.rerun()
        with t4:
            up = st.file_uploader("Muat naik Excel (.xlsx)", type=["xlsx"])
            if up and st.button("Ganti semua data dengan fail ini"):
                nd = pd.read_excel(up); nd.columns = [str(c).strip().upper() for c in nd.columns]
                conn.execute("DELETE FROM records")
                for _, r in nd.iterrows():
                    vals = tuple("" if pd.isna(r.get(k)) else str(r.get(k)).strip() for k in COLS)
                    conn.execute("INSERT INTO records(tarikh_masuk,tarikh_tamat,nama,jantina,umur,bangsa,warganegara,no_reman,dokumen,pegawai,nombor_fail,depot,tindakan,kesalahan,catatan) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals)
                conn.commit(); st.success(f"{len(nd):,} rekod diimport."); st.rerun()

# ============================================================================
#  PAGE: Analitik Reman
# ============================================================================
elif page == "Analitik Reman":
    st.subheader("Analitik Reman")
    a, b = st.columns(2)
    a.altair_chart(hbar(d, "akta", 8, NAVY2), width="stretch"); b.altair_chart(hbar(d, "bangsaU", 12, GOLD), width="stretch")
    st.subheader("Akta × Kumpulan Umur (% dalam akta)")
    h = d.dropna(subset=["band"]).groupby(["akta","band"]).size().reset_index(name="n")
    h["pct"] = (h["n"]/h.groupby("akta")["n"].transform("sum")*100).round(0)
    st.altair_chart(alt.Chart(h).mark_rect().encode(x=alt.X("band:N", sort=AGE_ORDER), y=alt.Y("akta:N", sort=AKTA_ORDER),
        color=alt.Color("pct:Q", scale=alt.Scale(scheme="blues")), tooltip=["akta","band",alt.Tooltip("pct:Q", title="%")]).properties(height=240), width="stretch")
    st.subheader("Korelasi Beban Kes & Kualiti Data (pegawai)")
    pg = d[d["pegawaiU"].str.len()>0].groupby("pegawaiU").agg(beban=("no_reman","size"), kualiti=("kesalahan", lambda s: round((1-(s.eq("")|s.eq("nan")).mean())*100))).reset_index()
    st.altair_chart(alt.Chart(pg).mark_circle(color=NAVY2, opacity=.7).encode(x="beban:Q", y=alt.Y("kualiti:Q", scale=alt.Scale(domain=[0,100])), size=alt.Size("beban:Q", scale=alt.Scale(range=[40,900])), tooltip=["pegawaiU","beban","kualiti"]).properties(height=300), width="stretch")
    st.subheader("Keutamaan Risiko")
    cc = d["label"].value_counts().reindex(["KRITIKAL","TINGGI","SEDERHANA","RENDAH"]).fillna(0).astype(int)
    q1, q2, q3, q4 = st.columns(4)
    q1.metric("Kritikal", f"{cc.get('KRITIKAL',0):,}"); q2.metric("Tinggi", f"{cc.get('TINGGI',0):,}")
    q3.metric("Sederhana", f"{cc.get('SEDERHANA',0):,}"); q4.metric("Rendah", f"{cc.get('RENDAH',0):,}")

# ============================================================================
#  PAGE: Laporan PDF
# ============================================================================
elif page == "Laporan PDF":
    st.subheader("Laporan PDF")
    st.caption(f"Penapis semasa: {FILT} · {len(d):,} rekod")
    o1, o2, o3, o4 = st.columns(4)
    opt = dict(kpi=o1.checkbox("Ringkasan KPI", True), tindakan=o2.checkbox("Tindakan", True),
               depot=o3.checkbox("Depot", True), senarai=o4.checkbox("Senarai Tahanan", True))
    if len(d) == 0:
        st.warning("Tiada tahanan dijumpai. Sila longgarkan penapis.")
    else:
        pdf = laporan_pdf(d, FILT, opt)
        st.download_button("⬇ Cetak / Simpan PDF", pdf, "ikawal_laporan.pdf", "application/pdf", type="primary")

# ============================================================================
#  PAGE: Cetak Reman 35
# ============================================================================
elif page == "Cetak Reman 35":
    st.subheader("Cetak Reman 35 (Notis Seksyen 35 — Bahasa Inggeris)")
    st.caption("No. Rujukan dibentuk daripada Awalan + Nombor Fail. Satu tahanan = satu helai A4.")
    mode = st.radio("Mod", ["Seorang", "Pukal (ikut Tarikh Masuk)"], horizontal=True)
    if mode == "Seorang":
        pick = st.selectbox("Pilih tahanan", records["id"].tolist(),
                            format_func=lambda i: f"{U(records.loc[records['id']==i,'nama'].iloc[0])} · {U(records.loc[records['id']==i,'no_reman'].iloc[0])}")
        rec = records.loc[records["id"] == pick].to_dict("records")[0]
        if st.button("Jana PDF Reman 35", type="primary"):
            st.session_state["r35_pdf"] = reman35_pdf([rec], settings)
        if st.session_state.get("r35_pdf"):
            st.download_button("⬇ Muat turun Reman 35 (PDF)", st.session_state["r35_pdf"], f"reman35_{U(rec['nama'])}.pdf", "application/pdf")
    else:
        tgl = st.text_input("Tarikh Masuk (DD.MM.YYYY)", (dt.date.today() - dt.timedelta(days=1)).strftime("%d.%m.%Y"))
        sel = records[records["tarikh_masuk"].astype(str).str.strip() == tgl.strip()]
        if len(sel) == 0:
            st.info(f"Tiada tahanan dengan Tarikh Masuk = {tgl}. Cuba tarikh lain.")
        else:
            st.write(f"{len(sel)} tahanan pada {tgl}:")
            st.dataframe(sel[["nama","no_reman","nombor_fail","warganegara","depot"]], width="stretch", hide_index=True)
            if st.button(f"Jana {len(sel)} Reman 35 (PDF)", type="primary"):
                st.session_state["r35_bulk"] = reman35_pdf(sel.to_dict("records"), settings)
            if st.session_state.get("r35_bulk"):
                st.download_button(f"⬇ Muat turun {len(sel)} Reman 35 (PDF)", st.session_state["r35_bulk"], "reman35_pukal.pdf", "application/pdf")

# ============================================================================
#  PAGE: Tetapan
# ============================================================================
elif page == "Tetapan":
    st.subheader("Tetapan Borang Reman 35")
    with st.form("set"):
        ref = st.text_input("No. Rujukan Atas (awalan)", settings["ref"])
        nm = st.text_input("Nama Ketua Unit", settings["nama"])
        jw = st.text_input("Jawatan Ketua Unit", settings["jawatan"])
        if st.form_submit_button("Simpan Tetapan", type="primary"):
            save_settings(conn, {"ref": ref, "nama": nm, "jawatan": jw}); st.success("Tetapan disimpan."); st.rerun()

# ============================================================================
#  PAGE: Devin
# ============================================================================
elif page == "Devin AI":
    st.subheader("Devin — Pembantu Data (setempat)")
    if "devin" not in st.session_state:
        st.session_state.devin = [("devin", "Hai, saya Devin 👋 Tanya pasal jumlah reman, warganegara, depot, atau kes Kritikal.")]
    def ans(q):
        ql = q.lower()
        if "kritikal" in ql: return f"**{int((d['label']=='KRITIKAL').sum()):,}** kes Kritikal."
        if "tertunggak" in ql: return f"**{int((d['status']=='TERTUNGGAK').sum()):,}** reman tertunggak."
        if "usir" in ql: return f"Kadar USIR: **{d['TKOD'].str.startswith('USIR').mean()*100:.1f}%**."
        if "filipina" in ql: return f"Filipina: **{int((d['warga']=='FILIPINA').sum()):,}** kes."
        if any(k in ql for k in ("jumlah","semua","berapa orang","keseluruhan")): return f"Jumlah reman: **{len(d):,}**."
        if "depot" in ql:
            vc = d["depotU"].value_counts(); return f"Depot paling ramai: **{vc.index[0]}** ({vc.iloc[0]:,})." if len(vc) else "Tiada data."
        if "pegawai" in ql:
            vc = d["pegawaiU"].replace("", np.nan).value_counts(); return f"Pegawai paling banyak kes: **{vc.index[0]}** ({vc.iloc[0]:,})." if len(vc) else "Tiada data."
        return "Saya hanya boleh jawab ikut data dalam sistem ini."
    for who, msg in st.session_state.devin:
        with st.chat_message("assistant" if who == "devin" else "user"): st.markdown(msg)
    q = st.chat_input("Tanya Devin...")
    if q:
        st.session_state.devin += [("user", q), ("devin", ans(q))]; st.rerun()

# ============================================================================
#  PAGE: Dokumentasi TDD
# ============================================================================
elif page == "Dokumentasi TDD":
    st.subheader("Dokumentasi — TDD IKAWAL")
    st.caption("Dokumen reka bentuk teknikal (kes penggunaan UC-1…UC-4 + saluran). Boleh dilihat / dimuat turun.")
    docs = os.path.join(HERE, "docs")
    md_path = os.path.join(docs, "TDD_IKAWAL_USE_CASES.md")
    if os.path.exists(md_path):
        md = open(md_path, encoding="utf-8").read()
        c1, c2, c3 = st.columns(3)
        c1.download_button("⬇ TDD (Markdown)", md.encode("utf-8"), "TDD_IKAWAL_USE_CASES.md", "text/markdown", width="stretch")
        for col, fn, label in ((c2, "TDD_IKAWAL_USE_CASES.pdf", "⬇ TDD (PDF)"), (c3, "TDD_IKAWAL.pdf", "⬇ TDD Seni Bina (PDF)")):
            fp = os.path.join(docs, fn)
            if os.path.exists(fp): col.download_button(label, open(fp, "rb").read(), fn, "application/pdf", width="stretch")
        st.divider()
        st.markdown(re.sub(r"```mermaid[\s\S]*?```", "> *(diagram Mermaid — lihat PDF/slaid)*\n", md))
    else:
        st.warning("Fail TDD tidak dijumpai.")

st.caption("IKAWAL · Streamlit · data: data/iringkawal_bpk2026.xlsx (SQLite) · Output AI adalah nasihat sahaja.")
