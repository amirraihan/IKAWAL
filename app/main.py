"""
Iringkawal Analyzer + Supervisor Dashboard - BPK 2026
=====================================================
Full-functional Flask + SQLite web application that mirrors the single-file
`app.html` dashboard. Runnable directly in Visual Studio Code.

Run (VS Code terminal):
    python -m pip install -r requirements.txt
    python -m app.main
Then open http://127.0.0.1:5000

In the cluster the app runs behind oauth2-proxy / Keycloak with
APP_AUTH_MODE=proxy: identity arrives in trusted proxy headers and the local
login form is bypassed. Locally APP_AUTH_MODE=local keeps the demo logins.

Demo logins (local mode; change via environment variables in production):
    admin / admin123         (Staff Iringkawal)
    penyelia / penyelia123   (Penyelia)
    piyusuf / pegawai123     (Boss)
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import sqlite3
import sys
import uuid
from functools import wraps

from flask import (
    Flask,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

# ----------------------------------------------------------------------------
# Optional heavy dependencies (the app degrades gracefully if missing)
# ----------------------------------------------------------------------------
try:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    HAS_OPENPYXL = True
except ImportError:  # pragma: no cover
    HAS_OPENPYXL = False

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as pdf_canvas
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )
    from reportlab.graphics.shapes import Drawing, Rect
    from reportlab.graphics.shapes import String as GString

    HAS_REPORTLAB = True
except ImportError:  # pragma: no cover
    HAS_REPORTLAB = False


# ---------------------------------------------------------------------------
# Paths and runtime configuration
# ---------------------------------------------------------------------------
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))          # app/
REPO_ROOT = os.path.dirname(PACKAGE_DIR)                          # repository root
STATIC_DIR = os.path.join(PACKAGE_DIR, "static")

# SQLite database shared with the IKAWAL engines (ikawal/bridge.py).
DB_PATH = os.environ.get("IKAWAL_DB", os.path.join(REPO_ROOT, "ikawal.db"))
# Bundled real dataset (imported manually: python -m app.main import).
DATASET_PATH = os.environ.get(
    "IKAWAL_DATASET", os.path.join(REPO_ROOT, "data", "iringkawal_bpk2026.xlsx")
)

# Authentication mode: "local" (login form, demo) or "proxy" (oauth2-proxy +
# Keycloak in the PCAI cluster; identity arrives in trusted proxy headers).
AUTH_MODE = os.environ.get(
    "APP_AUTH_MODE", os.environ.get("IKAWAL_AUTH_MODE", "local")
).strip().lower()
PUBLIC_URL = os.environ.get("APP_PUBLIC_URL", "").rstrip("/")

app = Flask(__name__)
app.secret_key = os.environ.get("IKAWAL_SECRET", "iringkawal-bpk-2026-dev-secret")
app.permanent_session_lifetime = dt.timedelta(minutes=30)

from uc4.phase3_reports.blueprint import uc4_bp
app.register_blueprint(uc4_bp)


# ---------------------------------------------------------------------------
# Platform health checks (used by the Helm chart probes)
# ---------------------------------------------------------------------------
@app.get("/health/live")
def health_live():
    return jsonify({"status": "alive"})


@app.get("/health/ready")
def health_ready():
    return jsonify({"status": "ready"})


# ---------------------------------------------------------------------------
# Identity: trust oauth2-proxy headers in proxy mode, else the login form
# ---------------------------------------------------------------------------
def _proxy_identity() -> tuple[str, str, str]:
    """Read the signed-in user, display name and groups from proxy headers."""
    user = (
        request.headers.get("X-Auth-Request-User")
        or request.headers.get("X-Forwarded-User")
        or request.headers.get("X-Auth-Request-Preferred-Username")
        or request.headers.get("X-Forwarded-Preferred-Username")
        or ""
    ).strip()
    preferred = (
        request.headers.get("X-Auth-Request-Preferred-Username")
        or request.headers.get("X-Forwarded-Preferred-Username")
        or user
    ).strip()
    groups = (
        request.headers.get("X-Auth-Request-Groups")
        or request.headers.get("X-Forwarded-Groups")
        or ""
    )
    return user, preferred, groups


def _role_from_groups(groups: str) -> str:
    """Map Keycloak groups to an app role. Defaults to IKAWAL_PROXY_ROLE."""
    raw = os.environ.get("IKAWAL_PROXY_ROLE_MAP", "").strip()
    if raw:
        try:
            mapping = json.loads(raw)
        except ValueError:
            mapping = {}
        if isinstance(mapping, dict):
            for group, role in mapping.items():
                if group and group in groups and role in ROLES:
                    return role
    fallback = os.environ.get("IKAWAL_PROXY_ROLE", "staff")
    return fallback if fallback in ROLES else "staff"


_PUBLIC_PATHS = ("/health/live", "/health/ready", "/login", "/logout", "/login/sso")


@app.before_request
def _apply_proxy_identity():
    # Only proxy / both modes consume proxy (SSO) identity; local mode ignores it.
    if AUTH_MODE not in ("proxy", "both"):
        return None
    public = (
        request.path in _PUBLIC_PATHS
        or request.path.startswith("/static/")
        or request.path.startswith("/oauth2/")
    )
    user, preferred, groups = _proxy_identity()
    if user:
        session["role"] = _role_from_groups(groups)
        session["name"] = preferred or user
        session["username"] = user
        return None
    if public or AUTH_MODE == "both":
        # Show the login page (form and/or SSO button) instead of blocking.
        return None
    return jsonify({"error": "Daftar masuk melalui URL aplikasi."}), 401


@app.after_request
def _security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response

# ----------------------------------------------------------------------------
# Roles & credentials
# ----------------------------------------------------------------------------
ROLES = {
    "staff": {
        "label": "Staff Iringkawal",
        "icon": "\U0001f9d1\u200d\U0001f4bc",
        "can": {"upload": True, "add": True, "edit": True, "del": True, "export": True},
    },
    "penyelia": {
        "label": "Penyelia",
        "icon": "\U0001f441\ufe0f",
        "can": {"upload": False, "add": False, "edit": True, "del": False, "export": True},
    },
    "boss": {
        "label": "Boss",
        "icon": "\U0001f9d1\u200d\u2708\ufe0f",
        "can": {"upload": False, "add": False, "edit": False, "del": False, "export": True},
    },
}

_DEFAULT_PASSWORDS = {
    "staff": os.environ.get("IKAWAL_PW_STAFF", "staff2026"),
    "penyelia": os.environ.get("IKAWAL_PW_PENYELIA", "penyelia2026"),
    "boss": os.environ.get("IKAWAL_PW_BOSS", "boss2026"),
}
PASSWORD_HASHES = {role: generate_password_hash(pw) for role, pw in _DEFAULT_PASSWORDS.items()}

# Akaun pengguna (nama pengguna + kata laluan) → peranan
_DEFAULT_USERS = {
    "admin":    {"pw": os.environ.get("IKAWAL_USER_ADMIN_PW", "admin123"),       "role": "staff",    "name": "ADMIN BPK"},
    "penyelia": {"pw": os.environ.get("IKAWAL_USER_PENYELIA_PW", "penyelia123"), "role": "penyelia", "name": "PENYELIA BPK"},
    "piyusuf":  {"pw": os.environ.get("IKAWAL_USER_PIYUSUF_PW", "pegawai123"),   "role": "boss",     "name": "PI YUSUF"},
}
USERS = {u: {"hash": generate_password_hash(v["pw"]), "role": v["role"], "name": v["name"]}
         for u, v in _DEFAULT_USERS.items()}

BLN = [
    "Januari", "Februari", "Mac", "April", "Mei", "Jun",
    "Julai", "Ogos", "September", "Oktober", "November", "Disember",
]

REC_FIELDS = [
    "nama", "jantina", "umur", "bangsa", "warganegara", "jenis_kesalahan",
    "nombor_reman", "nombor_fail", "depot", "pegawai", "tarikh_tamat_reman",
    "tindakan", "surat_rayuan", "tarikh_dibebaskan", "cara_bebas",
    "tarikh_masuk", "dokumen", "catatan",
]

# Location of the bundled real dataset is configured above (DATASET_PATH).


# ============================================================================
# Database
# ============================================================================
def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    db = sqlite3.connect(DB_PATH)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS records (
            id TEXT PRIMARY KEY,
            nama TEXT, jantina TEXT, umur INTEGER, bangsa TEXT, warganegara TEXT,
            jenis_kesalahan TEXT, nombor_reman TEXT, nombor_fail TEXT, depot TEXT,
            pegawai TEXT, tarikh_tamat_reman TEXT, tindakan TEXT, surat_rayuan TEXT,
            tarikh_dibebaskan TEXT, cara_bebas TEXT,
            tarikh_masuk TEXT, dokumen TEXT, catatan TEXT,
            created_at TEXT, updated_at TEXT
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT, user TEXT, role TEXT, action TEXT, detail TEXT
        )
        """
    )
    # lightweight migration for databases created before these columns existed
    existing = {row[1] for row in db.execute("PRAGMA table_info(records)")}
    for col in ("tarikh_masuk", "dokumen", "catatan"):
        if col not in existing:
            db.execute(f"ALTER TABLE records ADD COLUMN {col} TEXT")
    db.commit()
    db.close()


def load_dataset_into(db: sqlite3.Connection) -> int:
    """Import the bundled Excel/CSV dataset if available. Returns row count."""
    path = DATASET_PATH
    if not path or not os.path.exists(path):
        return 0
    try:
        if path.lower().endswith(".csv"):
            with open(path, "rb") as fh:
                rows = parse_csv_bytes(fh.read())
        else:
            if not HAS_OPENPYXL:
                return 0
            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
            ws = wb[wb.sheetnames[0]]
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
    except Exception:  # noqa: BLE001
        return 0
    records, _report = clean_rows(rows)
    for rec in records:
        rec["id"] = "r" + uuid.uuid4().hex[:10]
        _insert_record(db, rec)
    db.commit()
    return len(records)


def now_ts() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _insert_record(db: sqlite3.Connection, rec: dict) -> None:
    cols = REC_FIELDS + ["id", "created_at", "updated_at"]
    values = [rec.get(f) for f in REC_FIELDS] + [
        rec["id"],
        rec.get("created_at") or now_ts(),
        now_ts(),
    ]
    placeholders = ",".join("?" for _ in cols)
    db.execute(
        f"INSERT INTO records ({','.join(cols)}) VALUES ({placeholders})", values
    )


def row_to_dict(row: sqlite3.Row) -> dict:
    d = {k: row[k] for k in row.keys()}
    if d.get("umur") is None:
        d["umur"] = ""
    for f in REC_FIELDS:
        if d.get(f) is None:
            d[f] = ""
    return d


# ============================================================================
# Audit
# ============================================================================
def audit(action: str, detail: str = "") -> None:
    if "db" not in g:
        return
    user = session.get("name", "-")
    role = ROLES.get(session.get("role"), {}).get("label", "-")
    g.db.execute(
        "INSERT INTO audit (ts, user, role, action, detail) VALUES (?,?,?,?,?)",
        (now_ts(), user, role, action, detail or ""),
    )
    # keep only the most recent 400 entries
    g.db.execute(
        "DELETE FROM audit WHERE id NOT IN "
        "(SELECT id FROM audit ORDER BY id DESC LIMIT 400)"
    )
    g.db.commit()


# ============================================================================
# Auth helpers
# ============================================================================
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("role"):
            if request.path.startswith("/api/"):
                return jsonify({"error": "unauthenticated"}), 401
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def current_user() -> dict:
    role = session.get("role")
    if not role or role not in ROLES:
        return {"authenticated": False, "role": None, "name": None, "can": {}}
    return {
        "authenticated": True,
        "role": role,
        "label": ROLES[role]["label"],
        "icon": ROLES[role]["icon"],
        "name": session.get("name") or ROLES[role]["label"],
        "can": ROLES[role]["can"],
    }


def can(act: str) -> bool:
    return bool(ROLES.get(session.get("role"), {}).get("can", {}).get(act))


# ============================================================================
# Auto-clean engine (ported from app.html)
# ============================================================================
def norm_key(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str("" if s is None else s).lower())


def title_case(s) -> str:
    return re.sub(
        r"\b([a-z])", lambda m: m.group(1).upper(),
        str("" if s is None else s).lower(),
    ).strip()


def detect_field(h):
    n = norm_key(h)
    if not n:
        return None

    def has_any(keys):
        return any(k in n for k in keys)

    if has_any(["pegawai", "officer", "handle", "penyelia"]):
        return "pegawai"
    if "dokumen" in n or "document" in n:
        return "dokumen"
    if has_any(["catatan", "nota", "remark", "note"]):
        return "catatan"
    if "dibebas" in n:
        return "tarikh_dibebaskan"
    if "bebas" in n and "cara" in n:
        return "cara_bebas"
    if "masuk" in n and "tarikh" in n:
        return "tarikh_masuk"
    if "tarikh" in n and "reman" in n:
        return "tarikh_tamat_reman"
    if "tamat" in n:
        return "tarikh_tamat_reman"
    if "tarikh" in n:
        return "tarikh_tamat_reman"
    if "rayuan" in n:
        return "surat_rayuan"
    if "tindakan" in n:
        return "tindakan"
    if "fail" in n:
        return "nombor_fail"
    if "reman" in n:
        return "nombor_reman"
    if has_any(["depot", "lokasi", "cawangan", "balai"]):
        return "depot"
    if has_any(["kesalahan", "offence", "kes"]):
        return "jenis_kesalahan"
    if has_any(["bangsa", "race", "keturunan", "etnik"]) and has_any(
        ["warganegara", "nationality", "negara", "kewarganegaraan"]
    ):
        return "bangsa_warganegara"
    if has_any(["bangsa", "race", "keturunan", "etnik"]):
        return "bangsa"
    if has_any(["warganegara", "nationality", "kewarganegaraan"]):
        return "warganegara"
    if has_any(["jantina", "gender", "sex", "jk"]) and has_any(["umur", "age", "usia"]):
        return "jantina_umur"
    if has_any(["jantina", "gender", "sex", "jk"]):
        return "jantina"
    if has_any(["umur", "age", "usia"]):
        return "umur"
    if "nama" in n:
        return "nama"
    return None


def norm_jantina(v) -> str:
    s = str("" if v is None else v).lower()
    if re.search(r"perempuan|female|wanita|^p$|^f$|\bp\b", s):
        return "Perempuan"
    if re.search(r"lelaki|male|jantan|^l$|^m$|\bl\b", s):
        return "Lelaki"
    return ""


def clean_umur(v):
    if v is None or v == "":
        return ""
    m = re.search(r"(\d{1,3})", str(v))
    return int(m.group(1)) if m else ""


def norm_bangsa(v) -> str:
    s = title_case(v)
    if not s:
        return ""
    low = s.lower()
    for key, out in [
        ("melayu", "Melayu"), ("cina", "Cina"), ("chin", "Cina"),
        ("india", "India"), ("indian", "India"), ("bajau", "Bajau"),
        ("kadazan", "Kadazan"), ("dusun", "Dusun"),
        ("indonesia", "Indonesia"), ("filipin", "Filipina"),
    ]:
        if key in low:
            return out
    return s


def norm_negara(v) -> str:
    s = title_case(v)
    if not s:
        return ""
    low = s.lower()
    for key, out in [
        ("malaysia", "Malaysia"), ("indonesia", "Indonesia"), ("filipin", "Filipina"),
    ]:
        if key in low:
            return out
    return s


def split_bw(raw, rep) -> dict:
    s = str("" if raw is None else raw)
    parts = [p.strip() for p in re.split(r"[/|,\u2013\u2014-]+", s) if p.strip()]
    bangsa = negara = ""
    if len(parts) >= 2:
        a = norm_bangsa(parts[0])
        b = norm_negara(parts[1])
        a_is_nat = bool(re.match(r"^(malaysia|indonesia|filipina)$", a, re.I))
        bangsa = b if a_is_nat else a
        negara = a if a_is_nat else b
        rep["bw_split"] += 1
    else:
        one = parts[0] if parts else ""
        if re.match(r"^(malaysia|indonesia|filipina|malaysian|indonesian|filipino)$", one.strip(), re.I):
            negara = norm_negara(one)
        else:
            bangsa = norm_bangsa(one)
    return {"bangsa": bangsa, "warganegara": negara}


def split_ga(raw, rep) -> dict:
    s = str("" if raw is None else raw)
    if re.search(r"thn|tahun", s, re.I):
        rep["thn_removed"] += 1
    j = norm_jantina(s)
    u = clean_umur(s)
    if j or u != "":
        rep["ga_split"] += 1
    return {"jantina": j, "umur": u}


def norm_depot(v) -> str:
    s = str("" if v is None else v).lower()
    if "papar" in s or s.strip() == "dip":
        return "Papar"
    if "kinabalu" in s or "kk" in s or s.strip() == "dikk":
        return "Kota Kinabalu"
    return title_case(v)


def norm_tindakan(v) -> str:
    s = str("" if v is None else v).lower()
    if "usir" in s or s.strip() in ("usi", "usr"):
        return "Usir"
    if "sambung" in s:
        return "Sambung Reman"
    if "bebas" in s or "lepas" in s:
        return "Bebas"
    if "tuduh" in s or "mahkamah" in s:
        return "Tuduh di Mahkamah"
    if "agensi" in s:
        return "Hantar Agensi Lain"
    return title_case(v)


def norm_rayuan(v) -> str:
    s = str("" if v is None else v).lower()
    if "terima" in s:
        return "Diterima"
    if "semak" in s:
        return "Dalam Semakan"
    if "tiada" in s or "tidak" in s or "none" in s or s == "":
        return "Tiada"
    return title_case(v)


def norm_cara_bebas(v) -> str:
    s = str("" if v is None else v).lower()
    if "tanpa" in s:
        return "Bebas Tanpa Syarat"
    if "jamin" in s:
        return "Bebas Dengan Jaminan"
    if "mahkamah" in s or "perintah" in s:
        return "Bebas Atas Perintah Mahkamah"
    return title_case(v)


def to_iso_date(v) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        try:
            days = float(v) - 25569
            d = dt.datetime(1970, 1, 1) + dt.timedelta(days=days)
            return d.date().isoformat()
        except Exception:
            return ""
    s = str(v).strip()
    m = re.match(r"^(\d{4})[./-](\d{1,2})[./-](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", s)
    if m:
        y = m.group(3)
        y = ("20" + y) if len(y) == 2 else y
        return f"{y}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return ""


def clean_rows(rows: list[list]) -> tuple[list[dict], dict]:
    rep = {
        "total": 0, "thn_removed": 0, "ga_split": 0, "bw_split": 0,
        "dup": [], "date_empty": [], "mapped": [], "unmapped": [],
    }
    best_idx, best_score, best_map = 0, -1, []
    for i in range(min(len(rows), 12)):
        r = rows[i] or []
        score, mp = 0, []
        for cell in r:
            f = detect_field(cell)
            mp.append(f)
            if f:
                score += 1
        if score > best_score:
            best_score, best_idx, best_map = score, i, mp
    if best_score <= 0:
        return [], rep

    headers = rows[best_idx] or []
    mp = best_map
    for idx, h in enumerate(headers):
        f = mp[idx] if idx < len(mp) else None
        if f:
            rep["mapped"].append(f"{h} -> {f}")
        elif str(h).strip():
            rep["unmapped"].append(str(h))

    records: list[dict] = []
    for k in range(best_idx + 1, len(rows)):
        row = rows[k] or []
        if all(c == "" or c is None for c in row):
            continue
        rec = {f: "" for f in REC_FIELDS}
        for c in range(len(mp)):
            f = mp[c]
            if not f:
                continue
            raw = row[c] if c < len(row) else ""
            if raw is None:
                raw = ""
            if f == "jantina_umur":
                res = split_ga(raw, rep)
                if res["jantina"]:
                    rec["jantina"] = res["jantina"]
                if res["umur"] != "":
                    rec["umur"] = res["umur"]
            elif f == "bangsa_warganegara":
                res = split_bw(raw, rep)
                if res["bangsa"]:
                    rec["bangsa"] = res["bangsa"]
                if res["warganegara"]:
                    rec["warganegara"] = res["warganegara"]
            elif f == "umur":
                if re.search(r"thn|tahun", str(raw), re.I):
                    rep["thn_removed"] += 1
                rec["umur"] = clean_umur(raw)
            elif f == "jantina":
                rec["jantina"] = norm_jantina(raw) or title_case(raw)
            elif f == "bangsa":
                rec["bangsa"] = norm_bangsa(raw)
            elif f == "warganegara":
                rec["warganegara"] = norm_negara(raw)
            elif f == "depot":
                rec["depot"] = norm_depot(raw)
            elif f == "tindakan":
                rec["tindakan"] = norm_tindakan(raw)
            elif f == "surat_rayuan":
                rec["surat_rayuan"] = norm_rayuan(raw)
            elif f == "tarikh_tamat_reman":
                rec["tarikh_tamat_reman"] = to_iso_date(raw)
            elif f == "tarikh_masuk":
                rec["tarikh_masuk"] = to_iso_date(raw)
            elif f == "tarikh_dibebaskan":
                rec["tarikh_dibebaskan"] = to_iso_date(raw)
            elif f == "cara_bebas":
                rec["cara_bebas"] = norm_cara_bebas(raw)
            elif f == "nama":
                rec["nama"] = str(raw).strip()
            else:
                rec[f] = str(raw).strip()

        if not rec["nama"] and not rec["nombor_fail"]:
            continue
        if rec["jantina"] not in ("Lelaki", "Perempuan"):
            rec["jantina"] = norm_jantina(rec["jantina"]) or rec["jantina"] or "Lelaki"
        if rec["depot"] not in ("Papar", "Kota Kinabalu"):
            rec["depot"] = norm_depot(rec["depot"]) or rec["depot"] or "Kota Kinabalu"
        if not rec["tindakan"]:
            rec["tindakan"] = "Sambung Reman"
        if not rec["surat_rayuan"]:
            rec["surat_rayuan"] = "Tiada"
        if rec["tindakan"] != "Bebas":
            rec["tarikh_dibebaskan"] = ""
            rec["cara_bebas"] = ""
        if rec["umur"] == "":
            rec["umur"] = None
        records.append(rec)

    rep["total"] = len(records)
    counts: dict[str, int] = {}
    for r in records:
        key = dup_key(r)
        if key:
            counts[key] = counts.get(key, 0) + 1
    for key, n in counts.items():
        if n > 1:
            rep["dup"].append({"ref": key, "count": n})
    for r in records:
        if not r["tarikh_tamat_reman"]:
            rep["date_empty"].append(r["nama"] or "(tiada nama)")
    return records, rep


# ============================================================================
# Computed helpers
# ============================================================================
def today_date() -> dt.date:
    return dt.date.today()


def days_left(rec: dict):
    iso = rec.get("tarikh_tamat_reman")
    if not iso:
        return None
    try:
        d = dt.date.fromisoformat(iso)
    except ValueError:
        return None
    return (d - today_date()).days


def is_bebas(rec: dict) -> bool:
    return bool(rec.get("tarikh_dibebaskan"))


def status_semasa(rec: dict) -> str:
    return "SUDAH BEBAS" if is_bebas(rec) else "DALAM TAHANAN"


def is_urgent(rec: dict) -> bool:
    if is_bebas(rec):
        return False
    dl = days_left(rec)
    return dl is not None and dl <= 3


def has_rayuan(rec: dict) -> bool:
    return rec.get("surat_rayuan") in ("Diterima", "Dalam Semakan")


def dup_key(rec: dict) -> str:
    """Reference used for duplicate detection: the reman number, falling back
    to name + file number when the reman number is missing."""
    reman = (rec.get("nombor_reman") or "").strip().upper()
    if reman:
        return reman
    nama = (rec.get("nama") or "").strip().upper()
    fail = (rec.get("nombor_fail") or "").strip().upper()
    return f"{nama}|{fail}" if (nama or fail) else ""


def filtered_records(records, f_filter, f_search, f_officer, f_sort):
    def keep(r):
        if f_officer and ((r.get("pegawai") or "").strip() or "(Tiada Pegawai)") != f_officer:
            return False
        if f_filter == "urgent" and not is_urgent(r):
            return False
        if f_filter == "papar" and r.get("depot") != "Papar":
            return False
        if f_filter == "kk" and r.get("depot") != "Kota Kinabalu":
            return False
        if f_filter == "rayuan" and not has_rayuan(r):
            return False
        if f_filter == "bebas" and not is_bebas(r):
            return False
        if f_search:
            hay = " ".join(
                str(r.get(k) or "")
                for k in ("nama", "nombor_fail", "nombor_reman", "pegawai", "bangsa",
                          "jenis_kesalahan", "depot", "warganegara")
            ).lower()
            if f_search.lower() not in hay:
                return False
        return True

    out = [r for r in records if keep(r)]

    if f_sort == "nama":
        out.sort(key=lambda r: str(r.get("nama") or "").lower())
    elif f_sort == "pegawai":
        out.sort(key=lambda r: (str(r.get("pegawai") or "").lower(),
                                str(r.get("nama") or "").lower()))
    elif f_sort == "depot":
        out.sort(key=lambda r: (str(r.get("depot") or "").lower(),
                                str(r.get("nama") or "").lower()))
    else:
        out.sort(key=lambda r: (days_left(r) is None,
                                days_left(r) if days_left(r) is not None else 0))
    return out


def officer_stats(records):
    m: dict[str, int] = {}
    for r in records:
        k = (r.get("pegawai") or "").strip() or "(Tiada Pegawai)"
        m[k] = m.get(k, 0) + 1
    arr = [{"name": k, "count": v} for k, v in m.items()]
    arr.sort(key=lambda o: (-o["count"], o["name"].lower()))
    return arr


def count_by(records, key):
    m: dict[str, int] = {}
    for r in records:
        v = r.get(key) or "-"
        m[v] = m.get(v, 0) + 1
    return m


def dup_set(records):
    counts: dict[str, int] = {}
    for r in records:
        k = dup_key(r)
        if k:
            counts[k] = counts.get(k, 0) + 1
    return {k for k, n in counts.items() if n > 1}


# ============================================================================
# Period filtering (for reports)
# ============================================================================
def add_days(d: dt.date, n: int) -> dt.date:
    return d + dt.timedelta(days=n)


def period_records(records, period):
    if not period or period == "semua":
        return list(records)
    t = today_date()
    frm = to = None
    if period == "7":
        frm, to = t, add_days(t, 7)
    elif period == "30":
        frm, to = t, add_days(t, 30)
    elif period == "bulan":
        frm = t.replace(day=1)
        nxt = (frm + dt.timedelta(days=32)).replace(day=1)
        to = nxt - dt.timedelta(days=1)
    elif period == "tamat":
        to = add_days(t, -1)

    def keep(r):
        iso = r.get("tarikh_tamat_reman")
        if not iso:
            return False
        try:
            d = dt.date.fromisoformat(iso)
        except ValueError:
            return False
        if frm and d < frm:
            return False
        if to and d > to:
            return False
        return True

    out = [r for r in records if keep(r)]
    out.sort(key=lambda r: r.get("tarikh_tamat_reman") or "")
    return out


PERIOD_LABELS = {
    "semua": "Semua rekod",
    "7": "Mingguan \u00b7 7 hari akan datang",
    "30": "Bulanan \u00b7 30 hari akan datang",
    "bulan": "Bulan kalendar semasa",
    "tamat": "Sudah tamat reman",
}


def period_label(period: str) -> str:
    return PERIOD_LABELS.get(period, "Semua rekod")


# ============================================================================
# Laporan PDF (custom report)
# ============================================================================
CUSTOM_STATUS_LABELS = {
    "": "Semua",
    "dalam": "Dalam Depot",
    "bebas": "Sudah Bebas",
    "urgent": "Reman Tamat < 3 Hari",
}


def report_options(records) -> dict:
    """Distinct filter options for the custom report, drawn from the dataset."""

    def distinct(key):
        vals = {(r.get(key) or "").strip() for r in records}
        vals.discard("")
        return sorted(vals, key=lambda v: v.lower())

    def pegawai():
        vals = {(r.get("pegawai") or "").strip() for r in records}
        vals.discard("")
        return sorted(vals, key=lambda v: v.lower())

    return {
        "depot": ["Papar", "Kota Kinabalu"],
        "warganegara": distinct("warganegara"),
        "kesalahan": distinct("jenis_kesalahan"),
        "jantina": ["Lelaki", "Perempuan"],
        "bangsa": distinct("bangsa"),
        "pegawai": pegawai(),
        "months": BLN,
    }


def custom_filter_from_request() -> dict:
    """Read the custom-report filter values from the current request."""
    def g(name):
        return (request.args.get(name) or "").strip()

    frm = g("from")
    to = g("to")
    return {
        "depot": g("depot"),
        "warganegara": g("warganegara"),
        "kesalahan": g("kesalahan"),
        "jantina": g("jantina"),
        "bangsa": g("bangsa"),
        "pegawai": g("pegawai"),
        "frm": frm if frm.isdigit() else "",
        "to": to if to.isdigit() else "",
        "status": g("status"),
    }


def custom_filtered(records, f: dict) -> list:
    """Apply the custom-report filters to the whole record set."""
    def keep(rec):
        if f.get("depot") and rec.get("depot") != f["depot"]:
            return False
        if f.get("warganegara") and (rec.get("warganegara") or "").strip() != f["warganegara"]:
            return False
        if f.get("kesalahan") and (rec.get("jenis_kesalahan") or "").strip() != f["kesalahan"]:
            return False
        if f.get("jantina") and rec.get("jantina") != f["jantina"]:
            return False
        if f.get("bangsa") and (rec.get("bangsa") or "").strip() != f["bangsa"]:
            return False
        if f.get("pegawai") and (rec.get("pegawai") or "").strip() != f["pegawai"]:
            return False
        if f.get("status") == "dalam" and is_bebas(rec):
            return False
        if f.get("status") == "bebas" and not is_bebas(rec):
            return False
        if f.get("status") == "urgent" and not is_urgent(rec):
            return False
        if f.get("frm") or f.get("to"):
            iso = rec.get("tarikh_masuk") or ""
            if len(iso) < 7:
                return False
            try:
                month = int(iso[5:7])
            except ValueError:
                return False
            a = int(f["frm"]) if f.get("frm") else 1
            b = int(f["to"]) if f.get("to") else 12
            if a > b:
                a, b = b, a
            if month < a or month > b:
                return False
        return True

    return [r for r in records if keep(r)]


def describe_custom_filters(f: dict) -> str:
    parts = [
        "Depot: " + (f.get("depot") or "Semua"),
        "Warganegara: " + (f.get("warganegara") or "Semua"),
        "Jenis Kesalahan: " + (f.get("kesalahan") or "Semua"),
        "Jantina: " + (f.get("jantina") or "Semua"),
        "Bangsa: " + (f.get("bangsa") or "Semua"),
        "Pegawai: " + (f.get("pegawai") or "Semua"),
    ]
    if f.get("frm") or f.get("to"):
        a = BLN[int(f["frm"]) - 1] if f.get("frm") else BLN[0]
        b = BLN[int(f["to"]) - 1] if f.get("to") else BLN[11]
        parts.append("Tarikh Masuk: " + a + " \u2013 " + b)
    else:
        parts.append("Tarikh Masuk: Semua")
    parts.append("Status: " + CUSTOM_STATUS_LABELS.get(f.get("status") or "", "Semua"))
    return "  \u00b7  ".join(parts)


def bar_drawing(pairs, width, height, bar_color="#1D6FE0"):
    """A compact horizontal bar chart as a reportlab flowable."""
    d = Drawing(width, height)
    pairs = list(pairs)
    if not pairs:
        d.add(GString(4, height / 2, "Tiada data", fontSize=8,
                      fillColor=colors.HexColor("#5C6E8A")))
        return d
    maxv = max(v for _, v in pairs) or 1
    label_w = width * 0.42
    bar_area = width - label_w - 34
    row_h = height / len(pairs)
    for i, (label, val) in enumerate(pairs):
        y = height - (i + 1) * row_h + row_h * 0.22
        lab = label if len(label) <= 32 else label[:31] + "\u2026"
        d.add(GString(2, y + row_h * 0.18, lab, fontSize=6.8,
                      fillColor=colors.HexColor("#33486A")))
        bw = max(bar_area * (val / maxv), 0.6)
        d.add(Rect(label_w, y, bw, row_h * 0.6,
                   fillColor=colors.HexColor(bar_color), strokeColor=None))
        d.add(GString(label_w + bw + 3, y + row_h * 0.18, str(val), fontSize=6.8,
                      fillColor=colors.HexColor("#5C6E8A")))
    return d


# ============================================================================
# Routes: auth & pages
# ============================================================================
@app.route("/login", methods=["GET", "POST"])
def login():
    if AUTH_MODE == "proxy":
        # Identity is supplied by oauth2-proxy; the local form is bypassed.
        return redirect(url_for("app_shell"))
    error = ""
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        acc = USERS.get(username)
        if acc and check_password_hash(acc["hash"], password):
            session.permanent = True
            session["role"] = acc["role"]
            session["name"] = acc["name"]
            session["username"] = username
            audit("Log masuk", acc["name"])
            return redirect(url_for("app_shell"))
        error = "Nama pengguna atau kata laluan salah."
    sso = AUTH_MODE == "both" or bool(os.environ.get("SSO_LOGIN_URL"))
    return render_template(
        "login.html", error=error, sso=sso,
        sso_url=os.environ.get("SSO_LOGIN_URL", "/oauth2/start?rd=%2Fapp"),
    )


@app.route("/login/sso")
def login_sso():
    """Start the SSO/OIDC flow (via oauth2-proxy or an app-level IdP gateway)."""
    return redirect(os.environ.get("SSO_LOGIN_URL", "/oauth2/start?rd=%2Fapp"))


@app.route("/logout")
def logout():
    if session.get("role"):
        audit("Log keluar", ROLES.get(session["role"], {}).get("label", "-"))
    session.clear()
    if AUTH_MODE == "proxy":
        # End the oauth2-proxy session and return to the public origin.
        return redirect("/oauth2/sign_out?rd=/")
    return redirect(url_for("login"))


@app.route("/")
@login_required
def index():
    # Single homepage: serve the app.html hub (old server dashboard removed)
    return redirect(url_for("app_shell"))


@app.route("/app")
@login_required
def app_shell():
    """Serve the single-file app.html, wired to this JSON API."""
    return send_from_directory(STATIC_DIR, "app.html")


@app.route("/uc2")
@login_required
def uc2_page():
    """Serve the UC-2 infographic page."""
    return send_from_directory(STATIC_DIR, "infografik_uc2.html")


@app.route("/app.html")
def app_html_alias():
    return redirect(url_for("app_shell") if session.get("role") else url_for("login"))


# ============================================================================
# Routes: API
# ============================================================================
@app.route("/api/me")
@login_required
def api_me():
    return jsonify(current_user())


@app.route("/api/data")
@login_required
def api_data():
    db = get_db()
    rows = [row_to_dict(r) for r in db.execute("SELECT * FROM records ORDER BY created_at").fetchall()]
    records = rows

    # --- merge in IKAWAL engine results (UC-2/3/4) ---
    engine = {"by_risk": {}, "alerts": [], "alert_count": 0, "critical": 0, "high": 0}
    try:
        from ikawal.bridge import engine_bundle

        bundle = engine_bundle(records)
        for r in records:
            r.update(bundle["by_id"].get(r.get("id"), {}))
        engine = bundle["panel"]
    except Exception as exc:  # noqa: BLE001  (engines are optional)
        engine = {"error": str(exc), "by_risk": {}, "alerts": [],
                  "alert_count": 0, "critical": 0, "high": 0}

    f_filter = request.args.get("filter", "semua")
    f_search = request.args.get("q", "")
    f_officer = request.args.get("officer") or None
    f_sort = request.args.get("sort", "tarikh")

    listed = filtered_records(records, f_filter, f_search, f_officer, f_sort)

    active = [r for r in records if not is_bebas(r)]
    stats = {
        "total": len(active),
        "lelaki": sum(1 for r in active if r["jantina"] == "Lelaki"),
        "perempuan": sum(1 for r in active if r["jantina"] == "Perempuan"),
        "papar": sum(1 for r in active if r["depot"] == "Papar"),
        "kk": sum(1 for r in active if r["depot"] == "Kota Kinabalu"),
        "urgent": sum(1 for r in active if is_urgent(r)),
        "bebas": sum(1 for r in records if is_bebas(r)),
        "total_all": len(records),
    }
    counts = {
        "semua": len(records),
        "urgent": sum(1 for r in records if is_urgent(r)),
        "papar": sum(1 for r in records if r["depot"] == "Papar"),
        "kk": sum(1 for r in records if r["depot"] == "Kota Kinabalu"),
        "rayuan": sum(1 for r in records if has_rayuan(r)),
        "bebas": sum(1 for r in records if is_bebas(r)),
    }
    return jsonify({
        "records": listed,
        "all_count": len(records),
        "stats": stats,
        "counts": counts,
        "officers": officer_stats(records),
        "engine": engine,
        "charts": {
            "jantina": count_by(records, "jantina"),
            "bangsa": count_by(records, "bangsa"),
            "depot": count_by(records, "depot"),
            "kesalahan": count_by(records, "jenis_kesalahan"),
        },
        "dup": sorted(dup_set(records)),
    })


@app.route("/api/options")
@login_required
def api_options():
    """Distinct filter options for the Laporan PDF custom report."""
    db = get_db()
    rows = [row_to_dict(r) for r in db.execute("SELECT * FROM records").fetchall()]
    return jsonify(report_options(rows))


@app.route("/api/records", methods=["POST"])
@login_required
def api_create_record():
    if not can("add"):
        return jsonify({"error": "Tiada akses tambah rekod."}), 403
    data = request.get_json(silent=True) or {}
    rec = normalize_payload(data)
    if not rec["nama"]:
        return jsonify({"error": "Sila isi Nama."}), 400
    if not (rec["nombor_fail"] or rec["nombor_reman"]):
        return jsonify({"error": "Sila isi Nombor Reman atau Nombor Fail."}), 400
    if rec["tindakan"] == "Bebas" and not rec["tarikh_dibebaskan"]:
        return jsonify({"error": "Sila isi Tarikh Dibebaskan untuk tindakan Bebas."}), 400
    rec["id"] = "r" + uuid.uuid4().hex[:10]
    _insert_record(get_db(), rec)
    get_db().commit()
    _invalidate_derived_caches()
    audit("Tambah rekod", rec["nama"])
    return jsonify({"ok": True, "id": rec["id"]})


@app.route("/api/records/<rid>", methods=["PUT", "PATCH"])
@login_required
def api_update_record(rid):
    if not can("edit"):
        return jsonify({"error": "Tiada akses edit."}), 403
    data = request.get_json(silent=True) or {}
    rec = normalize_payload(data)
    if not rec["nama"]:
        return jsonify({"error": "Sila isi Nama."}), 400
    if not (rec["nombor_fail"] or rec["nombor_reman"]):
        return jsonify({"error": "Sila isi Nombor Reman atau Nombor Fail."}), 400
    if rec["tindakan"] == "Bebas" and not rec["tarikh_dibebaskan"]:
        return jsonify({"error": "Sila isi Tarikh Dibebaskan untuk tindakan Bebas."}), 400
    db = get_db()
    exists = db.execute("SELECT id FROM records WHERE id=?", (rid,)).fetchone()
    if not exists:
        return jsonify({"error": "Rekod tidak dijumpai."}), 404
    sets = ",".join(f"{f}=?" for f in REC_FIELDS)
    values = [rec[f] for f in REC_FIELDS] + [now_ts(), rid]
    db.execute(f"UPDATE records SET {sets}, updated_at=? WHERE id=?", values)
    db.commit()
    _invalidate_derived_caches()
    audit("Edit rekod", rec["nama"])
    return jsonify({"ok": True})


@app.route("/api/records/<rid>", methods=["DELETE"])
@login_required
def api_delete_record(rid):
    if not can("del"):
        return jsonify({"error": "Tiada akses padam."}), 403
    db = get_db()
    row = db.execute("SELECT nama FROM records WHERE id=?", (rid,)).fetchone()
    if not row:
        return jsonify({"error": "Rekod tidak dijumpai."}), 404
    db.execute("DELETE FROM records WHERE id=?", (rid,))
    db.commit()
    _invalidate_derived_caches()
    audit("Padam rekod", row["nama"])
    return jsonify({"ok": True})


@app.route("/api/records", methods=["DELETE"])
@login_required
def api_clear_records():
    if not can("del"):
        return jsonify({"error": "Tiada akses padam."}), 403
    db = get_db()
    db.execute("DELETE FROM records")
    db.commit()
    _invalidate_derived_caches()
    audit("Padam semua data", "")
    return jsonify({"ok": True})


def _norm_match(v: object) -> str:
    return re.sub(r"\s+", " ", str("" if v is None else v)).strip().upper()


def _append_ptu_note(catatan: str, line: str) -> tuple[str, bool]:
    clean = str(catatan or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.strip() for ln in clean.split("\n") if ln.strip()]
    if line in lines:
        return "\n".join(lines), False
    lines.append(line)
    return "\n".join(lines), True


@app.route("/api/records/ptu-note", methods=["POST"])
@login_required
def api_record_ptu_note():
    """Append the automatic PTU print line to CATATAN in SQLite."""
    if session.get("role") not in ("staff", "boss"):
        return jsonify({"error": "Tiada akses cetak PTU."}), 403
    data = request.get_json(silent=True) or {}
    nama = str(data.get("nama") or "").strip()
    reman = str(data.get("noReman") or data.get("nombor_reman") or "").strip()
    nombor_fail = str(data.get("nomborFail") or data.get("nombor_fail") or "").strip()
    tarikh_iso = to_iso_date(data.get("tarikhMasuk") or data.get("tarikh_masuk") or "")
    line = str(data.get("line") or "").strip()
    if not re.match(r"^PTU telah dicetak pada \d{2}/\d{2}/\d{4}$", line):
        line = "PTU telah dicetak pada " + dt.date.today().strftime("%d/%m/%Y")
    if not nama or not (reman or nombor_fail):
        return jsonify({"error": "Nama dan No. Reman diperlukan."}), 400

    db = get_db()
    rows = db.execute(
        "SELECT id, nama, nombor_reman, nombor_fail, tarikh_masuk, catatan FROM records"
    ).fetchall()
    target_nama = _norm_match(nama)
    target_reman = _norm_match(reman)
    target_fail = _norm_match(nombor_fail)
    matches = []
    if target_reman:
        matches = [
            r for r in rows
            if _norm_match(r["nama"]) == target_nama
            and _norm_match(r["nombor_reman"]) == target_reman
        ]
    if not matches and target_fail:
        matches = [
            r for r in rows
            if _norm_match(r["nama"]) == target_nama
            and _norm_match(r["nombor_fail"]) == target_fail
        ]
    if len(matches) > 1 and tarikh_iso:
        dated = [r for r in matches if (r["tarikh_masuk"] or "") == tarikh_iso]
        if dated:
            matches = dated
    if not matches:
        return jsonify({"ok": False, "error": "Rekod tidak dijumpai dalam pangkalan data."}), 404
    if len(matches) > 1:
        return jsonify({"ok": False, "error": "Lebih daripada satu rekod sepadan."}), 409

    row = matches[0]
    new_catatan, changed = _append_ptu_note(row["catatan"], line)
    if changed:
        db.execute(
            "UPDATE records SET catatan=?, updated_at=? WHERE id=?",
            (new_catatan, now_ts(), row["id"]),
        )
        audit("Cetak PTU", f"{row['nama']} · {line}")
        db.commit()
        _invalidate_derived_caches()
    return jsonify({"ok": True, "changed": changed, "id": row["id"], "line": line})


@app.route("/api/records/surat-rayuan", methods=["POST"])
@login_required
def api_record_surat_rayuan():
    """Save the Surat Rayuan free text (edited through Kemaskini) in SQLite."""
    if not can("edit"):
        return jsonify({"error": "Tiada akses edit."}), 403
    data = request.get_json(silent=True) or {}
    nama = str(data.get("nama") or "").strip()
    reman = str(data.get("noReman") or data.get("nombor_reman") or "").strip()
    nombor_fail = str(data.get("nomborFail") or data.get("nombor_fail") or "").strip()
    tarikh_iso = to_iso_date(data.get("tarikhMasuk") or data.get("tarikh_masuk") or "")
    surat = data.get("suratRayuan")
    if surat is None:
        surat = data.get("surat_rayuan") or ""
    surat = str(surat).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not nama or not (reman or nombor_fail):
        return jsonify({"error": "Nama dan No. Reman diperlukan."}), 400

    db = get_db()
    rows = db.execute(
        "SELECT id, nama, nombor_reman, nombor_fail, tarikh_masuk, surat_rayuan FROM records"
    ).fetchall()
    target_nama = _norm_match(nama)
    target_reman = _norm_match(reman)
    target_fail = _norm_match(nombor_fail)
    matches = []
    if target_reman:
        matches = [
            r for r in rows
            if _norm_match(r["nama"]) == target_nama
            and _norm_match(r["nombor_reman"]) == target_reman
        ]
    if not matches and target_fail:
        matches = [
            r for r in rows
            if _norm_match(r["nama"]) == target_nama
            and _norm_match(r["nombor_fail"]) == target_fail
        ]
    if len(matches) > 1 and tarikh_iso:
        dated = [r for r in matches if (r["tarikh_masuk"] or "") == tarikh_iso]
        if dated:
            matches = dated
    if not matches:
        return jsonify({"ok": False, "error": "Rekod tidak dijumpai dalam pangkalan data."}), 404
    if len(matches) > 1:
        return jsonify({"ok": False, "error": "Lebih daripada satu rekod sepadan."}), 409

    row = matches[0]
    old_value = str(row["surat_rayuan"] or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    changed = old_value != surat
    if changed:
        db.execute(
            "UPDATE records SET surat_rayuan=?, updated_at=? WHERE id=?",
            (surat, now_ts(), row["id"]),
        )
        audit("Edit rekod", f"{row['nama']} · Surat Rayuan")
        db.commit()
        _invalidate_derived_caches()
    return jsonify({"ok": True, "changed": changed, "id": row["id"]})


def normalize_payload(data: dict) -> dict:
    def s(key):
        v = data.get(key)
        return "" if v is None else str(v).strip()

    umur = data.get("umur")
    if umur in ("", None):
        umur_val = None
    else:
        try:
            umur_val = int(re.search(r"\d+", str(umur)).group())
        except (AttributeError, ValueError):
            umur_val = None

    rec = {
        "nama": s("nama"),
        "jantina": s("jantina") or "Lelaki",
        "umur": umur_val,
        "bangsa": s("bangsa"),
        "warganegara": s("warganegara"),
        "jenis_kesalahan": s("jenis_kesalahan"),
        "nombor_reman": s("nombor_reman"),
        "nombor_fail": s("nombor_fail"),
        "depot": s("depot") or "Papar",
        "pegawai": s("pegawai"),
        "tarikh_tamat_reman": to_iso_date(s("tarikh_tamat_reman")),
        "tindakan": norm_tindakan(s("tindakan")) or "Sambung Reman",
        "surat_rayuan": s("surat_rayuan"),
        "tarikh_dibebaskan": "",
        "cara_bebas": "",
        "tarikh_masuk": to_iso_date(s("tarikh_masuk")),
        "dokumen": s("dokumen"),
        "catatan": s("catatan"),
    }
    if rec["tindakan"] == "Bebas":
        rec["tarikh_dibebaskan"] = to_iso_date(s("tarikh_dibebaskan"))
        rec["cara_bebas"] = s("cara_bebas") or "Bebas Tanpa Syarat"
    if rec["jantina"] not in ("Lelaki", "Perempuan"):
        rec["jantina"] = norm_jantina(rec["jantina"]) or "Lelaki"
    return rec


# ----------------------------------------------------------------------------
# Import
# ----------------------------------------------------------------------------
def parse_csv_bytes(data: bytes):
    text = data.decode("utf-8-sig", errors="replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    delim = ";" if first.count(";") > first.count(",") else ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


def _invalidate_derived_caches() -> None:
    """Reset UC-2/3/4 derived state after the ``records`` table changes.

    The Dashboard/Senarai/Analitik read the DB directly, but the AI pages cache
    forecasts in memory and persist saved UC-4 reports. Without this the
    Sokongan Keputusan / Unjuran Tahanan / Laporan AI pages keep showing a
    snapshot of the pre-change data.
    """
    try:
        from ikawal.bridge import clear_caches

        clear_caches()
    except Exception:  # noqa: BLE001  (engines are optional)
        pass
    try:
        from uc4.phase3_reports.store import clear_reports

        clear_reports(DB_PATH)
    except Exception:  # noqa: BLE001
        pass


@app.route("/api/import", methods=["POST"])
@login_required
def api_import():
    if not can("upload"):
        return jsonify({"error": "Peranan anda tiada akses muat naik."}), 403
    up = request.files.get("file")
    if not up or not up.filename:
        return jsonify({"error": "Tiada fail dimuat naik."}), 400
    name = up.filename.lower()
    data = up.read()
    try:
        if name.endswith(".csv"):
            rows = parse_csv_bytes(data)
        else:
            if not HAS_OPENPYXL:
                return jsonify({"error": "Pustaka openpyxl tidak dipasang."}), 500
            wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
            ws = wb[wb.sheetnames[0]]
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"Gagal membaca fail: {exc}"}), 400

    records, report = clean_rows(rows)
    if not records:
        return jsonify({"error": "Tiada data sah ditemui dalam fail."}), 400

    db = get_db()
    db.execute("DELETE FROM records")
    for rec in records:
        rec["id"] = "r" + uuid.uuid4().hex[:10]
        _insert_record(db, rec)
    db.commit()
    _invalidate_derived_caches()
    audit("Muat naik fail", f"{up.filename} \u00b7 {len(records)} rekod")
    return jsonify({"ok": True, "count": len(records), "report": report})


# ----------------------------------------------------------------------------
# Export: PDF
# ----------------------------------------------------------------------------
@app.route("/api/export/pdf")
@login_required
def api_export_pdf():
    if not can("export"):
        return jsonify({"error": "Peranan anda tiada akses eksport."}), 403
    if not HAS_REPORTLAB:
        return jsonify({"error": "Pustaka reportlab tidak dipasang."}), 500
    period = request.args.get("period", "semua")
    db = get_db()
    records = [row_to_dict(r) for r in db.execute("SELECT * FROM records ORDER BY created_at").fetchall()]
    subset = period_records(records, period)
    if not subset:
        return jsonify({"error": "Tiada rekod dalam tempoh dipilih."}), 400

    pdf_bytes = build_pdf(subset, period_label(period))
    audit("Jana Laporan PDF", f"{period_label(period)} \u00b7 {len(subset)} rekod")
    filename = f"Iringkawal_Laporan_{dt.datetime.now():%Y%m%d_%H%M}.pdf"
    return send_file(io.BytesIO(pdf_bytes), as_attachment=True,
                     download_name=filename, mimetype="application/pdf")


@app.route("/api/export/pdf/custom")
@login_required
def api_export_pdf_custom():
    """PDF report following the user's own filters (all roles may use it)."""
    if not HAS_REPORTLAB:
        return jsonify({"error": "Pustaka reportlab tidak dipasang."}), 500
    f = custom_filter_from_request()
    db = get_db()
    records = [row_to_dict(r) for r in
               db.execute("SELECT * FROM records ORDER BY created_at").fetchall()]
    subset = custom_filtered(records, f)
    if not subset:
        return jsonify({"error": "Tiada rekod untuk penapis dipilih."}), 400
    label = describe_custom_filters(f)
    pdf_bytes = build_custom_pdf(subset, label)
    audit("Jana Laporan PDF (Pilihan)", f"{label} \u00b7 {len(subset)} rekod")
    filename = f"Iringkawal_Pilihan_{dt.datetime.now():%Y%m%d_%H%M}.pdf"
    return send_file(io.BytesIO(pdf_bytes), as_attachment=True,
                     download_name=filename, mimetype="application/pdf")


class _NumberedCanvas(pdf_canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self._footer(total)
            super().showPage()
        super().save()

    def _footer(self, total):
        w = self._pagesize[0]
        self.setFont("Helvetica", 7.5)
        self.setFillColorRGB(0.51, 0.57, 0.65)
        self.drawString(34, 18, "Iringkawal Analyzer + Supervisor Dashboard \u00b7 BPK 2026")
        self.drawRightString(w - 34, 18, f"Halaman {self._pageNumber} / {total}")


def build_pdf(records: list[dict], label: str) -> bytes:
    buf = io.BytesIO()
    page = landscape(A4)
    doc = SimpleDocTemplate(
        buf, pagesize=page, leftMargin=34, rightMargin=34,
        topMargin=74, bottomMargin=30,
        title="Iringkawal Analyzer - Laporan",
    )
    W = page[0]
    story = []
    styles = getSampleStyleSheet()

    def draw_header(canv, _doc):
        canv.saveState()
        canv.setFillColorRGB(10 / 255, 30 / 255, 63 / 255)
        canv.rect(0, page[1] - 56, W, 56, stroke=0, fill=1)
        canv.setFillColorRGB(20 / 255, 200 / 255, 182 / 255)
        canv.rect(0, page[1] - 59, W, 3, stroke=0, fill=1)
        canv.setFillColorRGB(1, 1, 1)
        canv.setFont("Helvetica-Bold", 15)
        canv.drawString(34, page[1] - 28, "IRINGKAWAL ANALYZER \u2014 LAPORAN PEMANTAUAN FAIL")
        canv.setFont("Helvetica", 8.5)
        canv.setFillColorRGB(195 / 255, 212 / 255, 235 / 255)
        canv.drawString(34, page[1] - 45, f"Bahagian Pengurusan Kesalahan (BPK) \u00b7 2026  \u2014  {label}")
        canv.drawRightString(
            W - 34, page[1] - 45,
            "Dijana: " + dt.datetime.now().strftime("%d %B %Y %H:%M"),
        )
        canv.restoreState()

    # KPI boxes
    kpis = [
        ("Total Tahanan", len(records)),
        ("Lelaki", sum(1 for r in records if r["jantina"] == "Lelaki")),
        ("Perempuan", sum(1 for r in records if r["jantina"] == "Perempuan")),
        ("Depot Papar", sum(1 for r in records if r["depot"] == "Papar")),
        ("Depot Kota Kinabalu", sum(1 for r in records if r["depot"] == "Kota Kinabalu")),
        ("Reman < 3 Hari", sum(1 for r in records if is_urgent(r))),
    ]
    gap = 9
    bw = (W - 68 - gap * 5) / 6
    kpi_row = [TableCell(str(v), k.upper()) for k, v in kpis]
    kpi_tbl = Table([kpi_row], colWidths=[bw] * 6)
    kpi_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F5F8FC")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CED8E6")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CED8E6")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(kpi_tbl)
    story.append(Spacer(1, 16))

    # Officer workload
    offs = officer_stats(records)
    maxc = offs[0]["count"] if offs else 0
    story.append(Paragraph("BEBAN KERJA PEGAWAI", ParagraphStyle(
        "h", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=10,
        textColor=colors.HexColor("#0A1E3F"))))
    story.append(Spacer(1, 6))
    off_data = [["Pegawai", "Jumlah Fail", "Peratus", "Catatan"]]
    for o in offs:
        pct = round(o["count"] / len(records) * 100) if records else 0
        off_data.append([o["name"], str(o["count"]), f"{pct}%",
                         "* Beban terbanyak" if o["count"] == maxc else ""])
    off_tbl = Table(off_data, colWidths=[240, 100, 90, 180])
    off_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#12305F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CED8E6")),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#FAFCFF")]),
    ]))
    story.append(off_tbl)
    story.append(Spacer(1, 16))

    # Records table
    story.append(Paragraph(f"SENARAI TAHANAN \u2014 {len(records)} REKOD", ParagraphStyle(
        "h2", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=10,
        textColor=colors.HexColor("#0A1E3F"))))
    story.append(Spacer(1, 6))
    head = ["Nama", "Jantina", "Umur", "Bangsa", "Warganegara", "Jenis Kesalahan",
            "No. Reman", "No. Fail", "Depot", "Pegawai", "Tamat Reman", "Tindakan",
            "Status", "Rayuan"]
    body = [head]
    urgent_rows = set()
    for i, r in enumerate(records, start=1):
        body.append([
            r["nama"], r["jantina"], "-" if r["umur"] == "" else str(r["umur"]),
            r["bangsa"], r["warganegara"], r["jenis_kesalahan"], r["nombor_reman"],
            r["nombor_fail"], r["depot"], r["pegawai"],
            r["tarikh_tamat_reman"] or "-", r["tindakan"], status_semasa(r),
            r["surat_rayuan"],
        ])
        if is_urgent(r):
            urgent_rows.add(i)
    weights = [1.7, 0.7, 0.45, 0.85, 0.95, 1.3, 1.0, 1.2, 0.9, 1.0, 0.95, 1.1, 0.95, 0.85]
    total_w = sum(weights)
    avail = W - 68
    col_w = [avail * x / total_w for x in weights]
    rec_tbl = Table(body, colWidths=col_w, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0A1E3F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 6),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#DCE6F2")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#FAFCFF")]),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for i in urgent_rows:
        style.append(("TEXTCOLOR", (0, i), (-1, i), colors.HexColor("#C03335")))
        style.append(("FONTNAME", (0, i), (-1, i), "Helvetica-Bold"))
    rec_tbl.setStyle(TableStyle(style))
    story.append(rec_tbl)

    doc.build(story, onFirstPage=draw_header, onLaterPages=draw_header,
              canvasmaker=_NumberedCanvas)
    return buf.getvalue()


def build_custom_pdf(subset: list[dict], filters_label: str) -> bytes:
    """PDF for the Laporan PDF custom report - filtered subset only."""
    buf = io.BytesIO()
    page = landscape(A4)
    W = page[0]
    doc = SimpleDocTemplate(
        buf, pagesize=page, leftMargin=34, rightMargin=34,
        topMargin=74, bottomMargin=30,
        title="Iringkawal Analyzer - Laporan Ikut Pilihan",
    )
    styles = getSampleStyleSheet()
    story: list = []
    head_style = ParagraphStyle(
        "h", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=10,
        textColor=colors.HexColor("#0A1E3F"),
    )
    small_style = ParagraphStyle(
        "s", parent=styles["Normal"], fontName="Helvetica", fontSize=8,
        textColor=colors.HexColor("#33486A"), leading=12,
    )

    def draw_header(canv, _doc):
        canv.saveState()
        canv.setFillColorRGB(10 / 255, 30 / 255, 63 / 255)
        canv.rect(0, page[1] - 56, W, 56, stroke=0, fill=1)
        canv.setFillColorRGB(20 / 255, 200 / 255, 182 / 255)
        canv.rect(0, page[1] - 59, W, 3, stroke=0, fill=1)
        canv.setFillColorRGB(1, 1, 1)
        canv.setFont("Helvetica-Bold", 15)
        canv.drawString(34, page[1] - 28,
                        "IRINGKAWAL ANALYZER \u2014 LAPORAN PDF")
        canv.setFont("Helvetica", 8.5)
        canv.setFillColorRGB(195 / 255, 212 / 255, 235 / 255)
        canv.drawString(34, page[1] - 45,
                        "Bahagian Pengurusan Kesalahan (BPK) \u00b7 2026")
        canv.drawRightString(
            W - 34, page[1] - 45,
            "Dijana: " + dt.datetime.now().strftime("%d %B %Y %H:%M"),
        )
        canv.restoreState()

    kpis = [
        ("Jumlah Dijumpai", len(subset)),
        ("Lelaki", sum(1 for r in subset if r["jantina"] == "Lelaki")),
        ("Perempuan", sum(1 for r in subset if r["jantina"] == "Perempuan")),
        ("Depot Papar", sum(1 for r in subset if r["depot"] == "Papar")),
        ("Depot Kota Kinabalu", sum(1 for r in subset if r["depot"] == "Kota Kinabalu")),
        ("Reman < 3 Hari", sum(1 for r in subset if is_urgent(r))),
        ("Sudah Bebas", sum(1 for r in subset if is_bebas(r))),
    ]
    gap = 8
    bw = (W - 68 - gap * 6) / 7
    kpi_row = [TableCell(str(v), k.upper()) for k, v in kpis]
    kpi_tbl = Table([kpi_row], colWidths=[bw] * 7)
    kpi_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F5F8FC")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CED8E6")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CED8E6")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(kpi_tbl)
    story.append(Spacer(1, 10))
    story.append(Paragraph("<b>Penapis dipilih:</b> " + filters_label, small_style))
    story.append(Spacer(1, 14))

    def summary_pairs(key, limit=None):
        m = count_by(subset, key)
        pairs = sorted(m.items(), key=lambda kv: (-kv[1], kv[0]))
        return pairs[:limit] if limit else pairs

    def summary_table(pairs, header, col_widths, total):
        data = [header]
        for name, n in pairs:
            pct = round(n / total * 100, 1) if total else 0
            data.append([name, str(n), f"{pct}%"])
        tbl = Table(data, colWidths=col_widths)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#12305F")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CED8E6")),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#FAFCFF")]),
        ]))
        return tbl

    warga_pairs = summary_pairs("warganegara")
    kes_pairs = summary_pairs("jenis_kesalahan", 15)
    total = len(subset)

    story.append(Paragraph("RINGKASAN MENGIKUT WARGANEGARA", head_style))
    story.append(Spacer(1, 6))
    story.append(summary_table(
        warga_pairs, ["Warganegara", "Bilangan", "Peratus"],
        [W - 68 - 150, 75, 75], total))
    story.append(Spacer(1, 14))

    story.append(Paragraph("RINGKASAN MENGIKUT JENIS KESALAHAN (15 teratas)", head_style))
    story.append(Spacer(1, 6))
    story.append(summary_table(
        kes_pairs, ["Jenis Kesalahan", "Bilangan", "Peratus"],
        [W - 68 - 150, 75, 75], total))
    story.append(Spacer(1, 16))

    story.append(Paragraph("CARTA MENGIKUT WARGANEGARA", head_style))
    story.append(Spacer(1, 4))
    story.append(bar_drawing(warga_pairs[:12], W - 68,
                             max(36, 11 * min(len(warga_pairs), 12) + 8), "#1D6FE0"))
    story.append(Spacer(1, 14))

    story.append(Paragraph("CARTA MENGIKUT JENIS KESALAHAN (10 teratas)", head_style))
    story.append(Spacer(1, 4))
    story.append(bar_drawing(kes_pairs[:10], W - 68,
                             max(36, 11 * min(len(kes_pairs), 10) + 8), "#0FB5A6"))
    story.append(Spacer(1, 16))

    story.append(Paragraph(f"SENARAI TAHANAN \u2014 {len(subset)} REKOD", head_style))
    story.append(Spacer(1, 6))
    head = ["Nama", "Jantina", "Umur", "Bangsa", "Warganegara", "Jenis Kesalahan",
            "No. Reman", "No. Fail", "Depot", "Pegawai", "Tamat Reman", "Tindakan",
            "Status", "Rayuan"]
    body = [head]
    urgent_rows = set()
    for i, r in enumerate(subset, start=1):
        body.append([
            r["nama"], r["jantina"], "-" if r["umur"] == "" else str(r["umur"]),
            r["bangsa"], r["warganegara"], r["jenis_kesalahan"], r["nombor_reman"],
            r["nombor_fail"], r["depot"], r["pegawai"],
            r["tarikh_tamat_reman"] or "-", r["tindakan"], status_semasa(r),
            r["surat_rayuan"],
        ])
        if is_urgent(r):
            urgent_rows.add(i)
    weights = [1.7, 0.7, 0.45, 0.85, 0.95, 1.3, 1.0, 1.2, 0.9, 1.0, 0.95, 1.1, 0.95, 0.85]
    total_w = sum(weights)
    avail = W - 68
    col_w = [avail * x / total_w for x in weights]
    rec_tbl = Table(body, colWidths=col_w, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0A1E3F")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 6),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#DCE6F2")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#FAFCFF")]),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for i in urgent_rows:
        style.append(("TEXTCOLOR", (0, i), (-1, i), colors.HexColor("#C03335")))
        style.append(("FONTNAME", (0, i), (-1, i), "Helvetica-Bold"))
    rec_tbl.setStyle(TableStyle(style))
    story.append(rec_tbl)

    doc.build(story, onFirstPage=draw_header, onLaterPages=draw_header,
              canvasmaker=_NumberedCanvas)
    return buf.getvalue()


class TableCell:
    """Tiny helper that renders a KPI box as a nested table (supports colour)."""

    def __new__(cls, value, label):
        v = Paragraph(
            f'<font size="14" color="#0A1E3F"><b>{value}</b></font>',
            ParagraphStyle("v", fontName="Helvetica-Bold", alignment=1, fontSize=14),
        )
        l = Paragraph(
            f'<font size="6.3" color="#5C6E8A">{label}</font>',
            ParagraphStyle("l", fontName="Helvetica", alignment=1, fontSize=6.5),
        )
        tbl = Table([[v], [l]])
        tbl.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2),
            ("TOPPADDING", (0, 0), (0, 0), 0),
            ("BOTTOMPADDING", (0, 0), (0, 0), 0),
            ("TOPPADDING", (0, 1), (0, 1), 0),
            ("BOTTOMPADDING", (0, 1), (0, 1), 0),
        ]))
        return tbl


# ----------------------------------------------------------------------------
# Audit endpoints
# ----------------------------------------------------------------------------
@app.route("/api/audit")
@login_required
def api_audit():
    db = get_db()
    rows = db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 400").fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/audit", methods=["DELETE"])
@login_required
def api_audit_clear():
    if not can("del"):
        return jsonify({"error": "Peranan anda tiada akses kosongkan log."}), 403
    db = get_db()
    db.execute("DELETE FROM audit")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/audit", methods=["POST"])
@login_required
def api_audit_add():
    data = request.get_json(silent=True) or {}
    audit(str(data.get("action") or ""), str(data.get("detail") or ""))
    return jsonify({"ok": True})


# ----------------------------------------------------------------------------
# CLI entry point
# ----------------------------------------------------------------------------
def reset_and_import() -> int:
    """Wipe records and re-import the bundled dataset (manual: python app.py import)."""
    init_db()
    db = sqlite3.connect(DB_PATH)
    db.execute("DELETE FROM records")
    db.commit()
    n = load_dataset_into(db)
    note = "Set data" if n else "Tiada fail dataset"
    db.execute(
        "INSERT INTO audit (ts, user, role, action, detail) VALUES (?,?,?,?,?)",
        (now_ts(), "system", "Sistem", "Reimport", f"{note} ({n} rekod)"),
    )
    db.commit()
    db.close()
    return n


# --- IKAWAL engines (UC-2/3/4) — optional, additive integration ---------
# Registered only if the `ikawal` package and its deps are importable, so the
# Iringkawal app still runs on its own. Adds /engine and /api/engine/* routes.
try:  # pragma: no cover
    from ikawal.flask_api import engine_bp  # type: ignore

    app.register_blueprint(engine_bp)
except Exception as _engine_exc:  # noqa: BLE001
    print(f"[ikawal] engines not loaded: {_engine_exc}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("import", "reimport", "load"):
        count = reset_and_import()
        print(f"Selesai: {count} rekod diimport ke {DB_PATH}")
        sys.exit(0)
    init_db()
    host = os.environ.get("IKAWAL_HOST", "127.0.0.1")
    port = int(os.environ.get("IKAWAL_PORT", "5000"))
    debug = os.environ.get("IKAWAL_DEBUG", "1") == "1"
    print("=" * 68)
    print("  Iringkawal Analyzer + Supervisor Dashboard - BPK 2026")
    print(f"  Dashboard : http://{host}:{port}/")
    print(f"  app.html  : http://{host}:{port}/app   (wired to this backend)")
    print("  Demo: staff2026 / penyelia2026 / boss2026")
    print("=" * 68)
    app.run(host=host, port=port, debug=debug)
