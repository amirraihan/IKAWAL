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
import contextlib
import sqlite3
import hashlib
import secrets
import datetime as dt

import pandas as pd
import numpy as np
import streamlit as st
import altair as alt

from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.platypus import (SimpleDocTemplate, BaseDocTemplate, PageTemplate, Frame, NextPageTemplate,
                                Paragraph, Spacer, Table, TableStyle, PageBreak, Image)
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
try:
    pdfmetrics.registerFont(TTFont("Tahoma", r"C:\Windows\Fonts\tahoma.ttf"))
    pdfmetrics.registerFont(TTFont("Tahoma-Bold", r"C:\Windows\Fonts\tahomabd.ttf"))
    TFONT = "Tahoma"; TFONT_B = "Tahoma-Bold"
except Exception:
    TFONT = FONT; TFONT_B = FONT_B
ASSETS = os.path.join(HERE, "assets")
LH_HEAD = os.path.join(ASSETS, "letterhead_head.png")
LH_FOOT = os.path.join(ASSETS, "letterhead_foot.png")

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
#  USERS + RBAC
# ============================================================================
RBAC = {
    "ADMIN":    {"dashboard":1,"senarai":1,"senaraiAdd":1,"senaraiEdit":1,"senaraiDelete":1,"upload":1,
                 "laporan":1,"reman":1,"reman35":1,"ptu":1,"pengguna":1},
    "PENYELIA": {"dashboard":1,"senarai":1,"senaraiAdd":0,"senaraiEdit":0,"senaraiDelete":0,"upload":0,
                 "laporan":1,"reman":1,"reman35":0,"ptu":0,"pengguna":0},
    "PEGAWAI":  {"dashboard":1,"senarai":1,"senaraiAdd":0,"senaraiEdit":1,"senaraiDelete":0,"upload":0,
                 "laporan":1,"reman":1,"reman35":0,"ptu":1,"pengguna":0},
}
ROLE_LABELS = {"ADMIN": "Admin", "PENYELIA": "Penyelia", "PEGAWAI": "Pegawai"}
RBAC_LABELS = [("dashboard", "Dashboard"), ("senarai", "Senarai Tahanan"), ("senaraiAdd", "Tambah Tahanan"),
               ("senaraiEdit", "Kemaskini Tahanan"), ("senaraiDelete", "Padam Tahanan"), ("upload", "Upload Excel"),
               ("laporan", "Laporan PDF"), ("reman", "Analitik Reman"), ("reman35", "Cetak Reman 35"),
               ("ptu", "Perintah Tahan Usir"), ("pengguna", "Pengguna (RBAC)")]
DEFAULT_USERS = [("admin", "ADMIN BPK", "ADMIN", "admin123"),
                 ("penyelia", "PENYELIA BPK", "PENYELIA", "penyelia123"),
                 ("piyusuf", "PI YUSUF", "PEGAWAI", "pegawai123")]


def hash_pw(pw, salt):
    return hashlib.sha256((salt + ":" + str(pw)).encode("utf-8")).hexdigest()


def ensure_users(c):
    c.execute("""CREATE TABLE IF NOT EXISTS users(
        username TEXT PRIMARY KEY, name TEXT, role TEXT, active INTEGER DEFAULT 1, salt TEXT, hash TEXT)""")
    c.commit()
    if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        for u, n, r, pw in DEFAULT_USERS:
            salt = secrets.token_hex(12)
            c.execute("INSERT INTO users(username,name,role,active,salt,hash) VALUES(?,?,?,1,?,?)",
                      (u, n, r, salt, hash_pw(pw, salt)))
        c.commit()


def auth_user(c, username, pw):
    row = c.execute("SELECT username,name,role,active,salt,hash FROM users WHERE lower(username)=lower(?)",
                    (str(username).strip(),)).fetchone()
    if not row: return None
    un, name, role, active, salt, h = row
    if not active: return None
    if hash_pw(pw, salt) != h: return None
    return {"username": un, "name": name, "role": role}


def get_users(c):
    return pd.read_sql_query("SELECT username,name,role,active FROM users ORDER BY role,username", c)


def save_user(c, username, name, role, active, pw=None, orig=None):
    if orig:
        if pw:
            salt = secrets.token_hex(12)
            c.execute("UPDATE users SET name=?,role=?,active=?,salt=?,hash=? WHERE username=?",
                      (name, role, 1 if active else 0, salt, hash_pw(pw, salt), orig))
        else:
            c.execute("UPDATE users SET name=?,role=?,active=? WHERE username=?",
                      (name, role, 1 if active else 0, orig))
    else:
        salt = secrets.token_hex(12)
        c.execute("INSERT INTO users(username,name,role,active,salt,hash) VALUES(?,?,?,?,?,?)",
                  (username, name, role, 1 if active else 0, salt, hash_pw(pw or "", salt)))
    c.commit()


def active_admins(c):
    return c.execute("SELECT COUNT(*) FROM users WHERE role='ADMIN' AND active=1").fetchone()[0]


ensure_users(conn)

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

# ---- Devin NLU (dataset sahaja) ----
_MONS = ["JANUARI", "FEBRUARI", "MAC", "APRIL", "MEI", "JUN", "JULAI", "OGOS", "SEPTEMBER", "OKTOBER", "NOVEMBER", "DISEMBER"]


def _nsec(s): return re.sub(r"\s+", "", U(s))


def _extract_section(q):
    T = U(q)
    m = re.search(r"\bKES\s*:?\s*(\d{1,4})\s*([A-Z])?\s*((?:\(\s*[0-9A-Z]{1,3}\s*\))*)", T)
    if m and (m.group(3) or m.group(2)): return _nsec(m.group(1) + (m.group(2) or "") + m.group(3))
    m = re.search(r"\bSEK(?:SYEN)?\.?\s*:?\s*(\d{1,4})\s*([A-Z])?\s*((?:\(\s*[0-9A-Z]{1,3}\s*\))*)", T)
    if m: return _nsec(m.group(1) + (m.group(2) or "") + m.group(3))
    m = re.search(r"(\d{1,4}[A-Z]?)\s*((?:\(\s*[0-9A-Z]{1,3}\s*\)){1,4})", T)
    if m: return _nsec(m.group(1) + m.group(2))
    m = re.search(r"\b(\d{1,3}[A-Z])\b", T)
    if m: return _nsec(m.group(1))
    return None


def _extract_period(q, has_reman):
    T = U(q); now = dt.date.today()
    m = re.search(r"\b(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})\b", T)
    if m:
        try: dd_ = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except Exception: dd_ = now
        return (dd_.strftime("%d-%m-%Y"), dd_, dd_)
    m = re.search(r"\b(20\d{2})\b", T)
    if m:
        y = int(m.group(1)); return (f"tahun {y}", dt.date(y, 1, 1), dt.date(y, 12, 31))
    for i, mo in enumerate(_MONS):
        if re.search(r"\b" + mo + r"\b", T):
            a = dt.date(now.year, i + 1, 1); b = (dt.date(now.year + (1 if i == 11 else 0), (i + 2 if i < 11 else 1), 1) - dt.timedelta(days=1))
            return (f"{mo.title()} {now.year}", a, b)
    if re.search(r"BULAN\s*NI\b|BULAN\s*INI\b|BULAN\s*SEMASA", T):
        a = now.replace(day=1); b = (dt.date(now.year + (1 if now.month == 12 else 0), (now.month % 12) + 1, 1) - dt.timedelta(days=1))
        return ("bulan ini", a, b)
    if re.search(r"BULAN\s*LEPAS|BULAN\s*LALU", T):
        m1 = now.replace(day=1) - dt.timedelta(days=1); return ("bulan lepas", m1.replace(day=1), m1)
    if re.search(r"HARI\s*NI\b|HARI\s*INI\b", T): return (now.strftime("%d-%m-%Y"), now, now)
    if "SEMALAM" in T: a = now - dt.timedelta(days=1); return (a.strftime("%d-%m-%Y"), a, a)
    if re.search(r"TAHUN\s*NI\b|TAHUN\s*INI\b|TAHUN\s*SEMASA", T): return (f"tahun {now.year}", dt.date(now.year, 1, 1), dt.date(now.year, 12, 31))
    if not has_reman:
        if re.search(r"MINGGU\s*NI\b|MINGGU\s*INI\b|MINGGU\s*SEMASA", T): return ("7 hari terakhir", now - dt.timedelta(days=6), now)
        if re.search(r"MINGGU\s*LEPAS|MINGGU\s*LALU", T): return ("minggu lepas", now - dt.timedelta(days=13), now - dt.timedelta(days=7))
    return None


def devin_answer(q, df):
    T = U(q)
    OUT = "Saya hanya boleh jawab berdasarkan data fail dalam sistem ini."
    if not T: return "Sila taip soalan anda."
    if re.search(r"SET\s*SEMULA|RESET|MULA\s*SEMULA|CLEAR", T): return "Konteks telah diset semula. Tanya soalan baharu tentang data tahanan."
    sec = _extract_section(q)
    has_reman = ("REMAN" in T or "TAMAT" in T)
    per = _extract_period(q, has_reman)
    peps = [p for p in df["pegawaiU"].dropna().unique() if p]
    peg = next((p for p in peps if p in T), None)
    if not peg:
        stop = {"PEGAWAI", "PALING", "TERBANYAK", "KES", "DENGAN", "SIAPA", "BANYAK", "JUMLAH", "SENARAI"}
        for tk in [x for x in re.findall(r"[A-Z0-9]+", T) if len(x) >= 4 and x not in stop]:
            m = [p for p in peps if tk in p.split()]
            if len(m) == 1: peg = m[0]; break
    deps = [d for d in df["depotU"].dropna().unique() if d]
    dep = "PAPAR" if "PAPAR" in T else ("KOTA KINABALU" if re.search(r"KOTA\s*KINABALU|\bKK\b", T) else None)
    wargas = [w for w in df["warga"].dropna().unique() if w]
    warga = next((w for w in wargas if w in T), None)
    if not warga:
        if "FILIPINO" in T or "PINOY" in T: warga = "FILIPINA"
        elif "CHINESE" in T or "CINA" in T: warga = "CHINA"
        elif "INDO" in T: warga = "INDONESIA"
    jantina = "PEREMPUAN" if re.search(r"PEREMPUAN|WANITA|FEMALE|GADIS", T) else ("LELAKI" if re.search(r"\bLELAKI\b|\bLAKI\b|MALE", T) else None)
    tind = None
    if "USIR" in T and "BLI" in T: tind = "USIR + BLI"
    elif "USIR" in T: tind = "USIR"
    elif "BEBAS" in T: tind = "BEBAS"
    rank = bool(re.search(r"PALING|TERBANYAK|TERTINGGI|RAMAI|MAX", T))
    rank_target = ("PEGAWAI" in T) or bool(re.search(r"WARGANEGARA|KEWARGANEGARAAN", T)) or ("DEPOT" in T)
    ents = [x for x in [peg, sec, dep, warga, jantina, tind] if x]
    total_kw = bool(re.search(r"JUMLAH|SEMUA|KESELURUHAN|BILANGAN|TAHANAN|FAIL|REKOD|ORANG", T))
    data_kw = bool(re.search(r"KES|FAIL|TAHANAN|REKOD|MASUK|DAFTAR|BERAPA|JUMLAH|BILANGAN|SENARAI|SIAPA|USIR|BEBAS|SEK|SEKSYEN|PEGAWAI|DEPOT|FILIPINA|INDONESIA|PEREMPUAN|LELAKI", T))
    stops = {"KES", "FAIL", "TAHANAN", "REKOD", "PEGAWAI", "PALING", "BANYAK", "SIAPA", "JUMLAH", "SEMUA", "SENARAI",
             "TUNJUK", "USIR", "BEBAS", "DENGAN", "ORANG", "BERAPA", "BULAN", "MINGGU", "TAHUN", "HARI", "MENGENAI",
             "TENTANG", "DALAM", "YANG", "UNTUK", "APAKAH", "SINI", "ITU"}
    cols_txt = [c for c in ["nama", "pegawai", "kesalahan", "depot", "warganegara", "tindakan", "nombor_fail", "no_reman", "bangsa", "dokumen", "catatan"] if c in df.columns]
    text_hit = None
    if not ents and per is None and not (rank and rank_target):
        if total_kw:
            return f"Jumlah keseluruhan dalam dataset semasa: **{len(df):,}** rekod."
        hay = " ".join(U(x) for c in cols_txt for x in df[c].tolist())
        for tk in [x for x in re.findall(r"[A-Z0-9.]{3,}", T) if x not in stops]:
            if tk in hay: text_hit = tk; break
        if not text_hit: return OUT
    elif not ents and per is not None and not data_kw and not (rank and rank_target):
        return OUT
    f = df.copy()
    desc = []
    if peg: f = f[f["pegawaiU"] == peg]; desc.append(f"Pegawai: {peg}")
    if sec: f = f[f["kesalahan"].map(_nsec).str.contains(re.escape(sec), na=False)]; desc.append(f"Seksyen: {sec}")
    if dep: f = f[f["depotU"] == dep]; desc.append(f"Depot: {dep}")
    if warga: f = f[f["warga"] == warga]; desc.append(f"Warganegara: {warga}")
    if jantina: f = f[f["jantinaU"] == jantina]; desc.append(f"Jantina: {jantina}")
    if text_hit:
        f = f[f[cols_txt].apply(lambda r: text_hit in U(" ".join(str(v) for v in r)), axis=1)]; desc.append(f"Teks: {text_hit}")
    if tind:
        f = f[f["TKOD"].str.contains(re.escape(tind), na=False)] if "BLI" in str(tind) else f[f["TKOD"].str.startswith(tind, na=False)]
        desc.append(f"Tindakan: {tind}")
    if per: f = f[(f["masuk"].dt.date >= per[1]) & (f["masuk"].dt.date <= per[2])]; desc.append(f"Tempoh: {per[0]}")
    descs = ", ".join(desc) or "semua rekod"
    if rank and "PEGAWAI" in T:
        g = f[f["pegawaiU"].str.len() > 0]
        if not len(g): return f"Tiada rekod dijumpai dalam dataset untuk: **{descs}**."
        vc = g["pegawaiU"].value_counts()
        return f"Pegawai paling banyak kes: **{vc.index[0]}** — **{vc.iloc[0]:,}** fail (daripada {len(f):,}). Tapisan: {descs}."
    if rank and re.search(r"WARGANEGARA|KEWARGANEGARAAN", T):
        vc = f["warga"].replace("", np.nan).dropna().value_counts()
        if not len(vc): return f"Tiada rekod dijumpai dalam dataset untuk: **{descs}**."
        return f"Warganegara paling ramai: **{vc.index[0]}** — **{vc.iloc[0]:,}** orang. Tapisan: {descs}."
    if rank and "DEPOT" in T:
        vc = f["depotU"].replace("", np.nan).dropna().value_counts()
        if not len(vc): return f"Tiada rekod dijumpai dalam dataset untuk: **{descs}**."
        return f"Depot paling ramai: **{vc.index[0]}** — **{vc.iloc[0]:,}** orang. Tapisan: {descs}."
    n = len(f)
    if n == 0: return f"Tiada rekod dijumpai dalam dataset untuk: **{descs}**."
    if re.search(r"SENARAI(?:KAN)?|TUNJUK|LIST|NYATA", T):
        names = [f"{U(r.nama)} — {U(r.nombor_fail) or U(r.no_reman) or '-'}" for r in f.head(20).itertuples()]
        more = f"\n\n… dan {n-20:,} lagi." if n > 20 else ""
        return f"**{n:,} fail** untuk tapisan: **{descs}**.\n" + "\n".join("- " + x for x in names) + more
    return f"**{n:,} fail** untuk tapisan: **{descs}** (daripada {len(df):,} rekod)."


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
        u = st.text_input("Nama Pengguna", placeholder="cth: admin")
        pw = st.text_input("Kata Laluan", type="password")
        ok = st.form_submit_button("Masuk", type="primary")
    if ok:
        a = auth_user(conn, u, pw)
        if a is None:
            st.error("Nama pengguna atau kata laluan salah, atau akaun dinyahaktifkan.")
        else:
            st.session_state.auth = a
            st.rerun()
    st.caption("Akaun lalai — Admin: **admin/admin123** · Penyelia: **penyelia/penyelia123** · Pegawai: **piyusuf/pegawai123**")


if not st.session_state.auth:
    login(); st.stop()

auth = st.session_state.auth
ROLE, USER, USERNAME = auth["role"], auth["name"], auth.get("username", auth["name"])


def can(perm):
    return bool(RBAC.get(ROLE, {}).get(perm, 0))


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


# ---- Perintah Tahan Usir (PTU) / Reman 34 / Removal Order ----
PTU_ADDR = {
    "A": ["Komandan", "Depot Imigresen Kota Kinabalu,", "Jabatan Imigresen Malaysia Negeri Sabah,",
          "Jln Keliangau Kokol, 89608 Kota Kinabalu,", "SABAH"],
    "B": ["Komandan", "Depot Imigresen Papar,", "Batu 30, Lebuh Raya Papar-Beaufort,", "89608 Papar, Sabah.", "Sabah"],
}


def _eng_long(d): return f"{d.day} {MONTHS_EN[d.month-1]} {d.year}"
def _eng_day(d): return f"{ordinal(d.day)} day of {MONTHS_EN[d.month-1].upper()} {d.year}"


def _person34(rec):
    return f"{U(rec['nama']) or '-'} ({jantina_en(rec['jantina'])}, {U(rec['umur']) or '-'} YEARS OLD, {U(rec['bangsa']) or '-'} / {nationality_en(rec['warganegara'])})"


def _person_ro(rec):
    return f"{U(rec['nama']) or '-'} ({jantina_en(rec['jantina'])}, {U(rec['umur']) or '-'}, {U(rec['bangsa']) or '-'} / {nationality_en(rec['warganegara'])})"


def _lh_head_foot(canv, size):
    w, h = size
    if os.path.exists(LH_HEAD):
        try: canv.drawImage(LH_HEAD, 0, h - 48.65*mm, width=w, height=48.65*mm, mask="auto")
        except Exception: pass
    if os.path.exists(LH_FOOT):
        try:
            fw, fh = 193.3*mm, 39.2*mm
            canv.drawImage(LH_FOOT, (w-fw)/2, 0, width=fw, height=fh, mask="auto")
        except Exception: pass


def ptu_pdf(records, s):
    buf = io.BytesIO()
    body = ParagraphStyle("pbody", fontName=FONT, fontSize=10.5, leading=12.6, alignment=TA_JUSTIFY)
    bodyn = ParagraphStyle("pbodyN", parent=body, alignment=TA_LEFT)
    bold = ParagraphStyle("pbold", parent=bodyn, fontName=FONT_B)
    right = ParagraphStyle("pright", parent=bodyn, alignment=TA_RIGHT)
    ref = (s.get("ref_ptu") or s.get("ref") or "IM.101/S-E/IK/803/4").strip()
    try: dd_ = dt.datetime.strptime(s.get("tarikh_ptu") or "", "%d.%m.%Y").date()
    except Exception: dd_ = dt.date.today()
    tgl_en = _eng_long(dd_)
    addr = PTU_ADDR.get(s.get("alamat_ptu", "A"), PTU_ADDR["A"])
    nama = (s.get("nama_ptu") or s.get("nama") or "").strip()
    gred = s.get("gred_ptu", "")
    jawatan = s.get("jawatan_ptu") or "Ketua Unit Iringkawal"
    bahagian = s.get("bahagian_ptu") or "Bahagian Penguatkuasa"
    jabatan = s.get("jabatan_ptu") or "Jabatan Imigresen Malaysia Negeri Sabah"
    gap = Spacer(1, 3*mm)
    meta = Table([[Paragraph(f"Ruj. Kami : {ref}", right)], [Paragraph(f"Tarikh&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;: {tgl_en}", right)]], colWidths=[166*mm])
    meta.setStyle(TableStyle([("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0),("BOTTOMPADDING",(0,0),(-1,-1),1)]))
    story = [meta, Spacer(1, 6*mm)]
    for i, ln in enumerate(addr):
        story.append(Paragraph(ln, bold if (i == 0 or i == len(addr)-1) else bodyn))
    story += [Spacer(1, 5*mm), Paragraph("Tuan,", bodyn), Spacer(1, 4*mm),
              Paragraph("ARAHAN PENGUSIRAN KE NEGARA ASAL", bold), Spacer(1, 4*mm),
              Paragraph("Dengan segala hormatnya saya diarah merujuk mengenai perkara di atas.", body), gap,
              Paragraph("2.&nbsp;&nbsp;&nbsp;Untuk makluman puan, adalah diputuskan bahawa tahanan Imigresen seperti di <b>Lampiran A</b> hendaklah diusir ke negara asal.", body), gap,
              Paragraph("3.&nbsp;&nbsp;&nbsp;Bersama-sama ini disertakan sesalinan dokumen berkaitan untuk rujukan dan tindakan pihak puan selanjutnya.", body), gap,
              Paragraph("i)&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Reman 34 dan Removal Order(RO)", bodyn),
              Paragraph("ii)&nbsp;&nbsp;&nbsp;&nbsp;Salinan Laporan Polis", bodyn),
              Paragraph("iii)&nbsp;&nbsp;&nbsp;Salinan muka depan Kertas Siasatan", bodyn), gap,
              Paragraph("4.&nbsp;&nbsp;&nbsp;Perhatian dan kerjasama pihak puan dalam perkara ini amatlah dihargai.", body),
              Spacer(1, 5*mm), Paragraph("Sekian, terima kasih.", bodyn), Spacer(1, 4*mm),
              Paragraph('&ldquo;MALAYSIA MADANI&rdquo;', bold), Paragraph('&ldquo;BERKHIDMAT UNTUK NEGARA&rdquo;', bold),
              Paragraph('&ldquo;INTEGRITI PROFESIONAL MESRA&rdquo;', bold), Spacer(1, 5*mm),
              Paragraph("Saya yang menjalankan amanah,", bodyn), Spacer(1, 16*mm),
              Paragraph(f"({nama}) {gred}".strip(), bold), Paragraph(jawatan, bold),
              Paragraph(bahagian, bold), Paragraph(jabatan, bold)]
    story.append(NextPageTemplate("lamp")); story.append(PageBreak())
    ltitle = ParagraphStyle("lt", parent=bold, alignment=TA_RIGHT, fontSize=11)
    data = [["BIL.", "NAMA", "JANTINA / UMUR", "BANGSA / WARGANEGARA", "NO. REMAN", "KESALAHAN", "TINDAKAN"]]
    for i, r in enumerate(records):
        jk = "P" if jantina_en(r.get("jantina")).startswith("F") else ("L" if jantina_en(r.get("jantina")).startswith("M") else "-")
        data.append([f"B{i+1}", U(r.get("nama")) or "-", f"{jk}/{U(r.get('umur')) or '-'}",
                     f"{U(r.get('bangsa')) or '-'}/{nationality_en(r.get('warganegara'))}", U(r.get("no_reman")) or "-",
                     U(r.get("kesalahan")) or "-", U(r.get("tindakan")) or "-"])
    tw = A4[1] - 44*mm
    widthsp = [tw*x for x in (0.042, 0.211, 0.127, 0.189, 0.094, 0.246, 0.091)]
    tbl = Table(data, colWidths=widthsp, repeatRows=1)
    tbl.setStyle(TableStyle([("FONT",(0,0),(-1,0),FONT_B,11),("FONT",(0,1),(-1,-1),FONT,11),
                             ("GRID",(0,0),(-1,-1),0.4,colors.black),("ALIGN",(0,0),(-1,-1),"CENTER"),("VALIGN",(0,0),(-1,-1),"TOP")]))
    lmeta = Table([[Paragraph(f"Ruj. Kami : {ref}", right)], [Paragraph(f"Tarikh&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;: {tgl_en}", right)]], colWidths=[tw])
    lmeta.setStyle(TableStyle([("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0),("BOTTOMPADDING",(0,0),(-1,-1),1)]))
    tamat = ParagraphStyle("tm", parent=bold, alignment=TA_CENTER, fontSize=11)
    story += [Paragraph("LAMPIRAN A", ltitle), Spacer(1, 4*mm), lmeta, Spacer(1, 3*mm), tbl,
              Spacer(1, 6*mm), Paragraph("------------------------TAMAT------------------------", tamat)]
    doci = BaseDocTemplate(buf, title="Surat PTU + Lampiran A", pagesize=A4)
    fp = Frame(22*mm, 41*mm, A4[0]-44*mm, A4[1]-50*mm-41*mm, id="fp")
    fl = Frame(22*mm, 12*mm, A4[1]-44*mm, A4[0]-24*mm, id="fl", topPadding=0, bottomPadding=0)
    doci.addPageTemplates([
        PageTemplate(id="portrait", frames=[fp], pagesize=A4, onPage=lambda c, d: _lh_head_foot(c, A4)),
        PageTemplate(id="lamp", frames=[fl], pagesize=landscape(A4)),
    ])
    doci.build(story)
    return buf.getvalue()


def reman34_pdf(records, s):
    buf = io.BytesIO()
    base = ParagraphStyle("dbody", fontName=TFONT, fontSize=11, leading=13.4)
    bold = ParagraphStyle("dbold", parent=base, fontName=TFONT_B)
    cen = ParagraphStyle("dcen", parent=bold, alignment=TA_CENTER)
    just = ParagraphStyle("djust", parent=base, alignment=TA_JUSTIFY)
    ind = ParagraphStyle("dind", parent=just, firstLineIndent=12.7*mm)
    rgt = ParagraphStyle("drgt", parent=bold, alignment=TA_RIGHT)
    ref = (s.get("ref_ptu") or s.get("ref") or "IM.101/S-E/IK/803/4").strip()
    try: dd_ = dt.datetime.strptime(s.get("tarikh_ptu") or "", "%d.%m.%Y").date()
    except Exception: dd_ = dt.date.today()
    dtl = _eng_day(dd_)
    jt = s.get("jawatan_en") or "Deputy Assistant Director of Immigration Malaysia,"
    jb = s.get("jabatan_en") or "Immigration Department Of Malaysia State Of Sabah."
    gel = s.get("gelaran_en") or "DEPUTY ASSISTANT DIRECTOR OF IMMIGRATION, IMMIGRATION DEPARTMENT OF MALAYSIA STATE OF SABAH"
    ketua = (s.get("nama_ptu") or s.get("nama") or "").strip()
    story = []
    for i, rec in enumerate(records):
        if i: story.append(PageBreak())
        person = _person34(rec)
        holder = f"Holder of {nationality_en(rec['warganegara'])} Passport No. {passport_of(rec)} Remand No : {U(rec['no_reman']) or '-'}"
        sig = [Paragraph(f"({ketua})", rgt), Paragraph(jt, rgt), Paragraph(jb, rgt)]
        line = Table([[""]], colWidths=[A4[0]-37.4*mm], rowHeights=[0.5]); line.setStyle(TableStyle([("LINEBELOW",(0,0),(-1,-1),0.7,colors.black)]))
        story += [Paragraph(f"REF: {ref}", bold), Spacer(1, 5.5*mm),
                  Paragraph("FORM 28", cen), Paragraph("MALAYSIA", cen), Paragraph("IMMIGRATION REGULATION, 1963", cen),
                  Paragraph("ORDER OF DETENTION", cen), Paragraph("(REGULATION 32)", cen), Spacer(1, 7*mm), line, Spacer(1, 4*mm),
                  Paragraph(f"TO:&nbsp;&nbsp;&nbsp;&nbsp;{person}", bold),
                  Paragraph(f"&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;{holder}", bold), Spacer(1, 5*mm),
                  Paragraph("WHEREAS an order has been made for your removal from the Federation under <b>section 56(2) of Immigration Act, 1959/63(Act 155)</b>:", ind), Spacer(1, 5*mm),
                  Paragraph("And whereas your detention is considered necessary until arrangements can be made for return to your country of citizenship.", ind), Spacer(1, 5*mm),
                  Paragraph(f"Now you know that I, <b>{ketua} ({gel})</b> by virtue the powers vested in me under sub-section (1) of Section 34 of the said Act do hereby order that you be detained in <b>IMMIGRATION DEPOT/PRISON MALAYSIA</b>", ind), Spacer(1, 5*mm),
                  Paragraph(f"Dated at IMMIGRATION DEPOT/PRISON MALAYSIA this {dtl}.", bold), Spacer(1, 16*mm)] + sig + [
                  Spacer(1, 10*mm), Paragraph("TO:&nbsp;&nbsp;&nbsp;&nbsp;OFFICER IN CHARGE,", bold),
                  Paragraph("&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;IMMIGRATION DEPOT/PRISON MALAYSIA", bold), Spacer(1, 5*mm),
                  Paragraph(f"Pursuant to the provisions of the above order you hereby required to receive into custody and detain the said <b>{person}</b> until such arrangement can be made for his/her removal from the Federation / Sabah / Sarawak.", just), Spacer(1, 5*mm),
                  Paragraph(f"Dated at IMMIGRATION DEPOT/PRISON MALAYSIA this {dtl}.", bold), Spacer(1, 26*mm)] + sig
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18.7*mm, rightMargin=18.7*mm, topMargin=24*mm, bottomMargin=24*mm,
                      title="Reman 34 (Form 28)").build(story)
    return buf.getvalue()


def ro_pdf(records, s):
    buf = io.BytesIO()
    base = ParagraphStyle("rbody", fontName=TFONT, fontSize=11, leading=13.4)
    bold = ParagraphStyle("rbold", parent=base, fontName=TFONT_B)
    cen = ParagraphStyle("rcen", parent=bold, alignment=TA_CENTER)
    just = ParagraphStyle("rjust", parent=base, alignment=TA_JUSTIFY)
    ind = ParagraphStyle("rind", parent=just, firstLineIndent=12.7*mm)
    rgt = ParagraphStyle("rrgt", parent=bold, alignment=TA_RIGHT)
    ref = (s.get("ref_ptu") or s.get("ref") or "IM.101/S-E/IK/803/4").strip()
    try: dd_ = dt.datetime.strptime(s.get("tarikh_ptu") or "", "%d.%m.%Y").date()
    except Exception: dd_ = dt.date.today()
    dtl = _eng_day(dd_)
    jt = s.get("jawatan_en") or "Deputy Assistant Director of Immigration Malaysia,"
    jb = s.get("jabatan_en") or "Immigration Department Of Malaysia State Of Sabah."
    gel = s.get("gelaran_en") or "DEPUTY ASSISTANT DIRECTOR OF IMMIGRATION, IMMIGRATION DEPARTMENT OF MALAYSIA STATE OF SABAH"
    ketua = (s.get("nama_ptu") or s.get("nama") or "").strip()
    dots = "." * 37
    story = []
    for i, rec in enumerate(records):
        if i: story.append(PageBreak())
        nm = U(rec['nama']); warga = nationality_en(rec['warganegara']); pas = passport_of(rec); reman = U(rec['no_reman']) or "-"
        line = Table([[""]], colWidths=[A4[0]-26.7*mm], rowHeights=[0.5]); line.setStyle(TableStyle([("LINEBELOW",(0,0),(-1,-1),0.7,colors.black)]))
        story += [Paragraph(ref, bold), Spacer(1, 6*mm),
                  Paragraph("ORDER OF REMOVAL", cen), Paragraph("SUBSECTION 56(2) IMMIGRATION ACT 1959/63 [ACT 155]", cen), Spacer(1, 6*mm),
                  Paragraph("WHEREAS the below mentioned person has been convicted of an offence under section 6 of the Immigration Act 1959/63 [Act 155]", ind), Spacer(1, 5*mm),
                  Paragraph(_person_ro(rec), cen), Paragraph(f"Holder of {warga} Passport No. {pas} Remand No : {reman}", cen), Spacer(1, 5*mm),
                  Paragraph("THUS the above mentioned person is liable to be removed from Malaysia in accordance with subsection 56(2) of the Immigration Act 1959/63 [Act155];", ind), Spacer(1, 5*mm),
                  Paragraph(f"NOW THEREFORE I, <b>{ketua} ({gel})</b> in exercise of the powers vested in me by virtue of paragraph 3(3)b of the immigration Act 1959/63 [Act 155] do hereby order the abovementioned person to be removed from Malaysia.", ind), Spacer(1, 10*mm),
                  Paragraph(f"({ketua})", bold), Paragraph(jt, bold), Paragraph(jb, bold), Spacer(1, 5*mm),
                  Paragraph(f"Dated this {dtl}.", bold), Spacer(1, 5*mm), line, Spacer(1, 2*mm),
                  Paragraph(f"<b>I, {nm} Holder of {warga} Passport No. {pas} Remand No: {reman}</b> hereby acknowledge the reception of this order in which its nature has been explicitly explained to me.", just), Spacer(1, 8*mm),
                  Paragraph(f"{nm},", rgt), Paragraph(f"Passport No. {pas}, Remand No: : {reman}", rgt), Spacer(1, 8*mm),
                  Paragraph("Explain by,", bold), Spacer(1, 10*mm), Paragraph(dots, base), Paragraph("(", base), Spacer(1, 8*mm),
                  Paragraph("Served by,", bold), Spacer(1, 10*mm), Paragraph(dots, base), Paragraph("(", base), Spacer(1, 8*mm),
                  Paragraph(f"Dated this {dtl}.", bold)]
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=13.35*mm, rightMargin=13.35*mm, topMargin=15*mm, bottomMargin=15*mm,
                      title="Removal Order").build(story)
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
st.sidebar.markdown(f"**{USER}**  \n`{ROLE}` · `{USERNAME}`")
if st.sidebar.button("Log keluar", width="stretch"):
    st.session_state.auth = None; st.rerun()
NAV_DEF = [("Dashboard", "dashboard"), ("Senarai Tahanan", "senarai"), ("Analitik Reman", "reman"),
           ("Laporan PDF", "laporan"), ("Cetak Reman 35", "reman35"), ("Perintah Tahan Usir", "ptu"),
           ("Pengguna", "pengguna"), ("Devin AI", None), ("Dokumentasi TDD", None)]
NAV = [lab for lab, perm in NAV_DEF if perm is None or can(perm)]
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

    if can("senaraiAdd") or can("senaraiEdit") or can("senaraiDelete") or can("upload"):
        st.divider(); st.subheader("Urus Rekod")
        _names = (["Tambah"] if can("senaraiAdd") else []) + (["Kemaskini"] if can("senaraiEdit") else []) + (["Padam"] if can("senaraiDelete") else []) + (["Import Excel"] if can("upload") else [])
        _objs = dict(zip(_names, st.tabs(_names)))
        t1, t2, t3, t4 = _objs.get("Tambah"), _objs.get("Kemaskini"), _objs.get("Padam"), _objs.get("Import Excel")
        recs_pick = records if can("senaraiDelete") else records[records["pegawai"].map(U) == USER]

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

        with (t1 or contextlib.nullcontext()):
            with st.form("add"):
                vals = fields("a")
                if st.form_submit_button("Simpan Tahanan", type="primary"):
                    if not vals["nama"].strip(): st.error("Nama wajib.")
                    else:
                        conn.execute(f"INSERT INTO records({','.join(vals.keys())}) VALUES({','.join(['?']*len(vals))})", tuple(vals.values()))
                        conn.commit(); st.success("Rekod disimpan."); st.rerun()
        with (t2 or contextlib.nullcontext()):
            if len(recs_pick) == 0:
                st.info("Tiada rekod untuk dikemaskini.")
            else:
                pick = st.selectbox("Pilih rekod", recs_pick["id"].tolist(), key="edit_pick",
                                    format_func=lambda i: f"{i} · " + U(recs_pick.loc[recs_pick['id']==i,'nama'].iloc[0]) if len(recs_pick.loc[recs_pick['id']==i]) else str(i))
                cur = recs_pick.loc[recs_pick["id"] == pick].to_dict("records")
                cur = cur[0] if cur else {}
                with st.form("edit"):
                    vals = fields("e", cur)
                    if st.form_submit_button("Kemaskini"):
                        sets = ", ".join(f"{k}=?" for k in vals)
                        conn.execute(f"UPDATE records SET {sets} WHERE id=?", tuple(vals.values()) + (pick,)); conn.commit()
                        st.success("Dikemaskini."); st.rerun()
        with (t3 or contextlib.nullcontext()):
            if len(recs_pick) == 0:
                st.info("Tiada rekod untuk dipadam.")
            else:
                pickd = st.selectbox("Pilih rekod untuk padam", recs_pick["id"].tolist(), key="del_pick",
                                     format_func=lambda i: f"{i} · " + U(recs_pick.loc[recs_pick['id']==i,'nama'].iloc[0]))
                nm = U(recs_pick.loc[recs_pick['id']==pickd,'nama'].iloc[0]) if len(recs_pick.loc[recs_pick['id']==pickd]) else ""
                ok = st.checkbox(f"Saya pasti mahu padam: {nm}")
                if st.button("Padam", type="primary", disabled=not ok):
                    conn.execute("DELETE FROM records WHERE id=?", (pickd,)); conn.commit(); st.warning("Dipadam."); st.rerun()
        with (t4 or contextlib.nullcontext()):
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
        _ids = dd["id"].tolist()
        if not _ids:
            st.info("Tiada tahanan.")
        else:
            _lbl35 = {i: f"{U(dd.loc[dd['id']==i,'nama'].iloc[0])} · {U(dd.loc[dd['id']==i,'no_reman'].iloc[0])}" for i in _ids}
            pick = st.selectbox("Pilih tahanan", _ids, format_func=lambda i: _lbl35.get(i, str(i)))
            rec = records.loc[records["id"] == pick].to_dict("records")[0]
            if st.button("Jana PDF Reman 35", type="primary"):
                st.session_state["r35_pdf"] = reman35_pdf([rec], settings)
            if st.session_state.get("r35_pdf"):
                st.download_button("⬇ Muat turun Reman 35 (PDF)", st.session_state["r35_pdf"], f"reman35_{U(rec['nama'])}.pdf", "application/pdf")
    else:
        tgl = st.date_input("Tarikh Masuk", dt.date.today() - dt.timedelta(days=1))
        sel = dd[dd["masuk"].dt.date == tgl]
        if len(sel) == 0:
            st.info(f"Tiada tahanan dengan Tarikh Masuk = {tgl.strftime('%d.%m.%Y')}. Cuba tarikh lain.")
        else:
            st.write(f"{len(sel)} tahanan pada {tgl.strftime('%d.%m.%Y')}:")
            st.dataframe(sel[["nama","no_reman","nombor_fail","warganegara","depot"]], width="stretch", hide_index=True)
            if st.button(f"Jana {len(sel)} Reman 35 (PDF)", type="primary"):
                st.session_state["r35_bulk"] = reman35_pdf(sel.to_dict("records"), settings)
            if st.session_state.get("r35_bulk"):
                st.download_button(f"⬇ Muat turun {len(sel)} Reman 35 (PDF)", st.session_state["r35_bulk"], "reman35_pukal.pdf", "application/pdf")

    st.divider()
    st.subheader("Tetapan Borang Reman 35")
    with st.form("set35"):
        ref = st.text_input("No. Rujukan Atas (awalan)", settings["ref"])
        nm = st.text_input("Nama Ketua Unit", settings["nama"])
        jw = st.text_input("Jawatan Ketua Unit", settings["jawatan"])
        if st.form_submit_button("Simpan Tetapan", type="primary"):
            save_settings(conn, {"ref": ref, "nama": nm, "jawatan": jw}); st.success("Tetapan disimpan."); st.rerun()

# ============================================================================
#  PAGE: Perintah Tahan Usir (PTU + Lampiran A, Reman 34, Removal Order)
# ============================================================================
elif page == "Perintah Tahan Usir":
    st.subheader("Perintah Tahan Usir — Surat PTU, Reman 34, Removal Order")
    st.caption("Pilih tahanan (ikut penapis sidebar), tetapkan maklumat surat, kemudian jana PDF.")
    ids = dd["id"].tolist()
    if len(ids) == 0:
        st.info("Tiada tahanan untuk penapis semasa.")
    else:
        _lbl = {i: f"{U(dd.loc[dd['id']==i,'nama'].iloc[0])} · {U(dd.loc[dd['id']==i,'no_reman'].iloc[0])}" for i in ids}
        chosen = st.multiselect("Pilih tahanan", ids, default=[], format_func=lambda i: _lbl.get(i, str(i)))
        st.caption(f"{len(chosen)} daripada {len(ids)} tahanan dipilih.")
        with st.expander("Maklumat Surat & Pegawai", expanded=True):
            c1, c2, c3 = st.columns(3)
            ref_ptu = c1.text_input("Ruj. Kami", settings.get("ref_ptu", settings.get("ref", "")))
            tarikh_ptu = c2.text_input("Tarikh (DD.MM.YYYY)", settings.get("tarikh_ptu", dt.date.today().strftime("%d.%m.%Y")))
            alamat = c3.selectbox("Alamat Komandan", ["A — Depot Kota Kinabalu", "B — Depot Papar"],
                                  index=(0 if settings.get("alamat_ptu", "A") == "A" else 1))
            nama_ptu = c1.text_input("Nama Penuh (tandatangan)", settings.get("nama_ptu", settings.get("nama", "")))
            gred_ptu = c2.text_input("Gred / Pangkat", settings.get("gred_ptu", "TPPI"))
            jawatan_ptu = c3.text_input("Jawatan", settings.get("jawatan_ptu", "Ketua Unit Iringkawal"))
            bahagian_ptu = c1.text_input("Bahagian", settings.get("bahagian_ptu", "Bahagian Penguatkuasa"))
            jabatan_ptu = c2.text_input("Jabatan", settings.get("jabatan_ptu", "Jabatan Imigresen Malaysia Negeri Sabah"))
            jawatan_en = c3.text_input("Jawatan (EN, Reman 34/RO)", settings.get("jawatan_en", "Deputy Assistant Director of Immigration Malaysia,"))
            jabatan_en = c1.text_input("Jabatan (EN, Reman 34/RO)", settings.get("jabatan_en", "Immigration Department Of Malaysia State Of Sabah."))
            gelaran_en = c2.text_input("Gelaran (EN dalam ayat)", settings.get("gelaran_en", "DEPUTY ASSISTANT DIRECTOR OF IMMIGRATION, IMMIGRATION DEPARTMENT OF MALAYSIA STATE OF SABAH"))
            if st.button("Simpan Maklumat Surat", type="primary"):
                save_settings(conn, {"ref_ptu": ref_ptu, "tarikh_ptu": tarikh_ptu, "alamat_ptu": alamat[0],
                                     "nama_ptu": nama_ptu, "gred_ptu": gred_ptu, "jawatan_ptu": jawatan_ptu,
                                     "bahagian_ptu": bahagian_ptu, "jabatan_ptu": jabatan_ptu,
                                     "jawatan_en": jawatan_en, "jabatan_en": jabatan_en, "gelaran_en": gelaran_en})
                st.success("Maklumat disimpan."); st.rerun()
        so = dict(settings); so.update({"ref_ptu": ref_ptu, "tarikh_ptu": tarikh_ptu, "alamat_ptu": alamat[0],
                                        "nama_ptu": nama_ptu, "gred_ptu": gred_ptu, "jawatan_ptu": jawatan_ptu,
                                        "bahagian_ptu": bahagian_ptu, "jabatan_ptu": jabatan_ptu,
                                        "jawatan_en": jawatan_en, "jabatan_en": jabatan_en, "gelaran_en": gelaran_en})
        base = dd[dd["id"].isin(chosen)].to_dict("records") if chosen else []
        if not base:
            st.warning("Sila pilih sekurang-kurangnya seorang tahanan.")
        else:
            b1, b2, b3 = st.columns(3)
            if b1.button("Jana Surat PTU + Lampiran A", type="primary"):
                st.session_state["ptu_pdf"] = ptu_pdf(base, so)
            if b2.button("Jana Reman 34"):
                st.session_state["r34_pdf"] = reman34_pdf(base, so)
            if b3.button("Jana Removal Order"):
                st.session_state["ro_pdf"] = ro_pdf(base, so)
            if st.session_state.get("ptu_pdf"):
                st.download_button("⬇ Surat PTU + Lampiran A (PDF)", st.session_state["ptu_pdf"], "surat_ptu_lampiran_a.pdf", "application/pdf")
            if st.session_state.get("r34_pdf"):
                st.download_button("⬇ Reman 34 (PDF)", st.session_state["r34_pdf"], "reman34.pdf", "application/pdf")
            if st.session_state.get("ro_pdf"):
                st.download_button("⬇ Removal Order (PDF)", st.session_state["ro_pdf"], "removal_order.pdf", "application/pdf")

# ============================================================================
#  PAGE: Pengguna (RBAC)
# ============================================================================
elif page == "Pengguna":
    st.subheader("Pengguna — Urus Akaun & RBAC")
    st.caption("Setiap pengguna mewarisi kebenaran mengikut peranannya.")
    us = get_users(conn)
    if len(us):
        us_disp = us.copy()
        us_disp["role"] = us_disp["role"].map(lambda r: ROLE_LABELS.get(r, r))
        us_disp["active"] = us_disp["active"].map(lambda a: "Aktif" if a else "Nyahaktif")
        st.dataframe(us_disp.rename(columns={"username": "NAMA PENGGUNA", "name": "NAMA PENUH", "role": "PERANAN", "active": "STATUS"}),
                     width="stretch", hide_index=True)
    st.markdown("**Kawalan Akses Ikut Peranan (RBAC)**")
    rows_rb = [{"KEBENARAN": lab, "Admin": "✓" if RBAC["ADMIN"][k] else "—",
                "Penyelia": "✓" if RBAC["PENYELIA"][k] else "—", "Pegawai": "✓" if RBAC["PEGAWAI"][k] else "—"}
               for k, lab in RBAC_LABELS]
    st.dataframe(pd.DataFrame(rows_rb), width="stretch", hide_index=True)
    st.divider()
    ta, tb = st.tabs(["Tambah Pengguna", "Kemaskini / Padam"])
    with ta:
        with st.form("adduser"):
            c1, c2, c3 = st.columns(3)
            nu = c1.text_input("Nama Pengguna").strip()
            nn = c2.text_input("Nama Penuh")
            nr = c3.selectbox("Peranan (RBAC)", ["ADMIN", "PENYELIA", "PEGAWAI"], key="nu_role")
            npw = c1.text_input("Kata Laluan", type="password", key="nu_pw")
            if st.form_submit_button("Tambah Pengguna", type="primary"):
                if not nu or not nn.strip(): st.error("Nama pengguna & nama penuh wajib.")
                elif not npw: st.error("Kata laluan wajib untuk pengguna baharu.")
                elif conn.execute("SELECT 1 FROM users WHERE lower(username)=lower(?)", (nu,)).fetchone(): st.error("Nama pengguna sudah wujud.")
                else:
                    save_user(conn, nu, U(nn), nr, True, pw=npw); st.success("Pengguna ditambah."); st.rerun()
    with tb:
        ulist = get_users(conn)["username"].tolist()
        if not ulist:
            st.info("Tiada pengguna.")
        else:
            pu = st.selectbox("Pilih pengguna", ulist, key="pu")
            row = conn.execute("SELECT name,role,active FROM users WHERE username=?", (pu,)).fetchone()
            c1, c2, c3 = st.columns(3)
            en = c1.text_input("Nama Penuh", row[0] if row else "", key="eu_name")
            er = c2.selectbox("Peranan", ["ADMIN", "PENYELIA", "PEGAWAI"],
                              index=(["ADMIN","PENYELIA","PEGAWAI"].index(row[1]) if row and row[1] in ["ADMIN","PENYELIA","PEGAWAI"] else 0), key="eu_role")
            ea = c3.selectbox("Status", ["Aktif", "Nyahaktif"], index=(0 if (row and row[2]) else 1), key="eu_active")
            epw = st.text_input("Kata Laluan Baharu (biar kosong jika tidak tukar)", type="password", key="eu_pw")
            cc1, cc2 = st.columns(2)
            if cc1.button("Simpan Perubahan", type="primary"):
                if pu == USERNAME and (er != ROLE or ea == "Nyahaktif"): st.error("Tidak boleh ubah peranan/status akaun sendiri.")
                elif row and row[1] == "ADMIN" and (er != "ADMIN" or ea == "Nyahaktif") and active_admins(conn) <= 1: st.error("Tidak boleh nyahaktif/turun satu-satunya Admin.")
                else:
                    save_user(conn, pu, U(en), er, ea == "Aktif", pw=(epw or None), orig=pu); st.success("Dikemaskini."); st.rerun()
            if cc2.button("Padam Pengguna"):
                if pu == USERNAME: st.error("Tidak boleh padam akaun sendiri.")
                elif row and row[1] == "ADMIN" and active_admins(conn) <= 1: st.error("Tidak boleh padam satu-satunya Admin.")
                else:
                    conn.execute("DELETE FROM users WHERE username=?", (pu,)); conn.commit(); st.warning("Pengguna dipadam."); st.rerun()

# ============================================================================
#  PAGE: Devin
# ============================================================================
elif page == "Devin AI":
    st.subheader("Devin — Pembantu Data (setempat)")
    st.caption("Tanya soalan bebas — jawapan hanya daripada data dalam sistem ini.")
    if "devin" not in st.session_state:
        st.session_state.devin = [("devin", "Hai, saya Devin 👋 Tanya apa-apa pasal data tahanan (cth: “fail Furqan 6(1)(C)”, “pegawai paling banyak kes bulan ni”, “kes USIR di Papar minggu lepas”).")]
    for who, msg in st.session_state.devin:
        with st.chat_message("assistant" if who == "devin" else "user"): st.markdown(msg)
    q = st.chat_input("Tanya Devin...")
    if q:
        st.session_state.devin += [("user", q), ("devin", devin_answer(q, dd))]; st.rerun()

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
