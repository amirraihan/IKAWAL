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
import hashlib
import hmac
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
# Akaun pengguna: peranan UI (RBAC) <-> peranan backend
ROLE_TO_UI = {"staff": "ADMIN", "penyelia": "PENYELIA", "boss": "PEGAWAI"}
UI_TO_ROLE = {"ADMIN": "staff", "PENYELIA": "penyelia", "PEGAWAI": "boss"}
ROLE_UI = ("ADMIN", "PENYELIA", "PEGAWAI")
USERNAME_RE = re.compile(r"^[a-z0-9._]+$")
USERNAME_ERR = (
    "Nama pengguna hanya boleh mengandungi huruf kecil, nombor, "
    "titik (.) dan garis bawah (_); tiada ruang atau kurungan."
)

# Akaun lalai (local mode; kata laluan boleh diganti melalui env)
_DEFAULT_USERS = {
    "admin": {
        "pw": os.environ.get("IKAWAL_USER_ADMIN_PW", "admin123"),
        "role": "ADMIN", "name": "ADMIN BPK", "source": "manual", "jawatan": "Admin",
    },
    "penyelia": {
        "pw": os.environ.get("IKAWAL_USER_PENYELIA_PW", "penyelia123"),
        "role": "PENYELIA", "name": "PENYELIA BPK", "source": "manual", "jawatan": "Penyelia",
    },
    "piyusuf": {
        "pw": os.environ.get("IKAWAL_USER_PIYUSUF_PW", "pegawai123"),
        "role": "PEGAWAI", "name": "PI YUSUF", "source": "pegawai", "jawatan": "",
    },
}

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


def ensure_users_table(db: sqlite3.Connection) -> None:
    """Create the accounts table used by both Senarai Pengguna and /login."""
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            username_norm TEXT NOT NULL,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'PEGAWAI',
            active INTEGER NOT NULL DEFAULT 1,
            source TEXT NOT NULL DEFAULT 'manual',
            pegawai_id TEXT,
            jawatan TEXT,
            password_hash TEXT NOT NULL DEFAULT '',
            legacy_salt TEXT,
            legacy_hash TEXT,
            legacy_algo TEXT,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_norm "
        "ON users(username_norm)"
    )
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_pegawai_id "
        "ON users(pegawai_id) WHERE pegawai_id IS NOT NULL AND pegawai_id <> ''"
    )
    db.commit()
    count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count == 0:
        _seed_default_users(db)
        db.commit()


def init_db() -> None:
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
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
    ensure_users_table(db)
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
# User accounts (Senarai Pengguna + /login share this table)
# ============================================================================
def normalize_username_input(value) -> str:
    return str("" if value is None else value).strip().lower()


def clean_person_name(value) -> str:
    return " ".join(str("" if value is None else value).split()).strip().upper()


def clean_label(value) -> str:
    return " ".join(str("" if value is None else value).split()).strip()


def normalize_role_ui(value) -> str | None:
    raw = str("" if value is None else value).strip().upper()
    if raw in ROLE_UI:
        return raw
    legacy = {"STAFF": "ADMIN", "BOSS": "PEGAWAI", "PENYELIA": "PENYELIA", "ADMIN": "ADMIN", "PEGAWAI": "PEGAWAI"}
    return legacy.get(raw)


def validate_username_format(username: str) -> str:
    if not username:
        return "Nama pengguna wajib diisi."
    if not USERNAME_RE.match(username):
        return USERNAME_ERR
    return ""


def officer_id_for(name) -> str:
    norm = clean_person_name(name)
    return "pg_" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


def list_officers(db: sqlite3.Connection) -> list[dict]:
    """Senarai pegawai unik daripada dataset rekod (lajur pegawai)."""
    try:
        rows = db.execute(
            "SELECT DISTINCT TRIM(pegawai) AS pegawai FROM records "
            "WHERE TRIM(COALESCE(pegawai, '')) <> ''"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    seen: dict[str, dict] = {}
    for row in rows:
        name = clean_person_name(row["pegawai"])
        if not name:
            continue
        oid = officer_id_for(name)
        if oid not in seen:
            seen[oid] = {"id": oid, "name": name, "jawatan": "", "unit": ""}
    return sorted(seen.values(), key=lambda x: x["name"])


def find_officer(db: sqlite3.Connection, pegawai_id: str) -> dict | None:
    pid = str(pegawai_id or "").strip()
    if not pid:
        return None
    for off in list_officers(db):
        if off["id"] == pid:
            return off
    return None


def find_officer_by_name(db: sqlite3.Connection, name: str) -> dict | None:
    target = clean_person_name(name)
    if not target:
        return None
    for off in list_officers(db):
        if clean_person_name(off["name"]) == target:
            return off
    return None


def serialize_user(row) -> dict:
    d = dict(row)
    return {
        "id": d.get("id"),
        "username": d.get("username") or "",
        "name": d.get("name") or "",
        "role": d.get("role") or "PEGAWAI",
        "active": bool(d.get("active", 1)),
        "source": d.get("source") or "manual",
        "pegawai_id": d.get("pegawai_id") or None,
        "jawatan": d.get("jawatan") or "",
        "created_at": d.get("created_at") or "",
        "updated_at": d.get("updated_at") or "",
    }


def _seed_default_users(db: sqlite3.Connection) -> None:
    for username, cfg in _DEFAULT_USERS.items():
        role = normalize_role_ui(cfg.get("role")) or "PEGAWAI"
        source = "pegawai" if str(cfg.get("source", "manual")).lower() == "pegawai" else "manual"
        name = clean_person_name(cfg.get("name"))
        jawatan = clean_label(cfg.get("jawatan"))
        pegawai_id = None
        if source == "pegawai":
            off = find_officer_by_name(db, name)
            pegawai_id = off["id"] if off else officer_id_for(name)
            if off:
                name = off["name"]
                jawatan = off.get("jawatan") or jawatan
        ts = now_ts()
        db.execute(
            "INSERT INTO users (id, username, username_norm, name, role, active, source, "
            "pegawai_id, jawatan, password_hash, created_at, updated_at) "
            "VALUES (?,?,?,?,?,1,?,?,?,?,?,?)",
            (
                "u" + uuid.uuid4().hex[:10],
                username.lower(),
                username.lower(),
                name,
                role,
                source,
                pegawai_id,
                jawatan,
                generate_password_hash(cfg.get("pw") or ""),
                ts,
                ts,
            ),
        )


def _verify_legacy_hash(acc: dict, password: str) -> bool:
    expected = str(acc.get("legacy_hash") or "").strip().lower()
    if not expected:
        return False
    salt = str(acc.get("legacy_salt") or "")
    algo = str(acc.get("legacy_algo") or "sha256").strip().lower()
    payload = salt + ":" + str(password)
    if algo == "sha256":
        actual = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    elif algo == "fb":
        h = 5381
        for ch in payload:
            h = ((h << 5) + h + ord(ch)) & 0xFFFFFFFF
        actual = "fb" + format(h, "x")
    else:
        return False
    return hmac.compare_digest(actual, expected)


def verify_user_password(db: sqlite3.Connection, acc: dict, password: str) -> bool:
    stored = str(acc.get("password_hash") or "")
    if stored:
        try:
            if check_password_hash(stored, password):
                return True
        except Exception:  # noqa: BLE001
            pass
    if _verify_legacy_hash(acc, password):
        # Naik taraf hash akaun lama kepada kaedah Werkzeug yang sama dengan login.
        db.execute(
            "UPDATE users SET password_hash=?, legacy_salt=NULL, legacy_hash=NULL, "
            "legacy_algo=NULL, updated_at=? WHERE id=?",
            (generate_password_hash(password), now_ts(), acc["id"]),
        )
        db.commit()
        return True
    return False


def authenticate_user(db: sqlite3.Connection, username, password) -> tuple[dict | None, str]:
    uname = normalize_username_input(username)
    if not uname:
        return None, "Nama pengguna wajib diisi."
    row = db.execute(
        "SELECT * FROM users WHERE username_norm=?", (uname,)
    ).fetchone()
    if not row:
        return None, "Nama pengguna tidak dijumpai."
    acc = dict(row)
    if not acc.get("active"):
        return None, "Akaun tidak aktif. Sila hubungi Admin."
    if not verify_user_password(db, acc, str(password or "")):
        return None, "Kata laluan salah."
    return acc, ""


def _active_admin_count(db: sqlite3.Connection, exclude_id: str | None = None) -> int:
    if exclude_id:
        row = db.execute(
            "SELECT COUNT(*) FROM users WHERE role='ADMIN' AND active=1 AND id != ?",
            (exclude_id,),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT COUNT(*) FROM users WHERE role='ADMIN' AND active=1"
        ).fetchone()
    return int(row[0] or 0)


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


def current_officer_scope(db: sqlite3.Connection | None = None) -> dict:
    """Return the own-file scope for ordinary officers (backend role ``boss``).

    Uses the same matching as the original Dashboard "Fail Saya": the
    signed-in account name (``session['name']``, the same value returned as
    ``name`` by ``/api/me``) compared case-insensitively with whitespace
    normalised against ``records.pegawai``. Admin/Penyelia keep full access.

    This scope is applied only by the Cetak Surat Pengesahan (Surat ke Depot)
    data endpoint; Dashboard, Senarai Tahanan and other modules keep using the
    full dataset.
    """
    if session.get("role") != "boss":
        return {"restricted": False, "officer_name": ""}
    name = clean_person_name(session.get("name") or ROLES["boss"]["label"])
    return {"restricted": True, "officer_name": name}


def record_in_officer_scope(record, scope: dict) -> bool:
    if not scope.get("restricted"):
        return True
    target = scope.get("officer_name") or ""
    if not target:
        return False
    try:
        pegawai = record["pegawai"]
    except (KeyError, IndexError, TypeError):
        pegawai = record.get("pegawai") if hasattr(record, "get") else ""
    return clean_person_name(pegawai) == target


def scoped_records(db: sqlite3.Connection, rows=None) -> list[dict]:
    """Filter record dicts/rows to the signed-in officer's own file.

    Used only by the Cetak Surat Pengesahan (Surat ke Depot) endpoint.
    """
    if rows is None:
        rows = [row_to_dict(r) for r in db.execute(
            "SELECT * FROM records ORDER BY created_at"
        ).fetchall()]
    scope = current_officer_scope(db)
    if not scope["restricted"]:
        return rows
    return [r for r in rows if record_in_officer_scope(r, scope)]


def current_user() -> dict:
    role = session.get("role")
    if not role or role not in ROLES:
        return {"authenticated": False, "role": None, "name": None, "can": {}}
    name = session.get("name") or ROLES[role]["label"]
    return {
        "authenticated": True,
        "id": session.get("user_id") or None,
        "username": session.get("username") or name,
        "role": role,
        "label": ROLES[role]["label"],
        "icon": ROLES[role]["icon"],
        "name": name,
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
    # Nilai asal dikekalkan (Title Case); tiada senarai padanan dummy.
    return title_case(v)


def norm_negara(v) -> str:
    # Nilai asal dikekalkan (Title Case); tiada senarai padanan dummy.
    return title_case(v)


def split_bw(raw, rep) -> dict:
    """Pisah lajur gabungan BANGSA/WARGANEGARA mengikut susunan tajuk.

    Tiada andaian senarai kewarganegaraan tertentu: bahagian pertama = bangsa,
    bahagian kedua = warganegara (jika ada).
    """
    s = str("" if raw is None else raw)
    parts = [p.strip() for p in re.split(r"[/|,–—-]+", s) if p.strip()]
    bangsa = negara = ""
    if len(parts) >= 2:
        bangsa = norm_bangsa(parts[0])
        negara = norm_negara(parts[1])
        rep["bw_split"] += 1
    elif parts:
        bangsa = norm_bangsa(parts[0])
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
    raw = str("" if v is None else v).strip()
    if not raw:
        return ""
    try:
        from ikawal.constants import DEPOT_DISPLAY
        up = raw.upper()
        if up in DEPOT_DISPLAY:
            return DEPOT_DISPLAY[up]
    except Exception:  # pragma: no cover
        pass
    return title_case(raw)


def norm_tindakan(v, manual="") -> str:
    """Kekalkan nilai Tindakan tepat daripada data. Hanya ejaan huruf besar/kecil
    bagi nilai yang benar-benar wujud dalam dataset dinormalkan; nilai lain
    (cth 'Chen') dikekalkan supaya ditanda Perlu Semakan Data, bukan dipetakan
    kepada kategori rekaan."""
    raw = str("" if v is None else v).strip()
    if not raw:
        return ""
    canon = {
        "USIR": "Usir",
        "BEBAS": "Bebas",
        "SAMBUNG REMAN": "Sambung Reman",
    }
    return canon.get(raw.upper(), raw)


def norm_rayuan(v) -> str:
    # Nilai asal dikekalkan; hanya kosong menjadi "Tiada" (nilai lazim dataset).
    return title_case(v) or "Tiada"


def norm_cara_bebas(v) -> str:
    # Nilai asal dikekalkan; kolum ini tiada nilai dalam dataset semasa.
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
            rec["jantina"] = norm_jantina(rec["jantina"]) or rec["jantina"]
        rec["depot"] = norm_depot(rec["depot"]) or rec["depot"]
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


def _tindakan_info(rec: dict) -> dict:
    from ikawal.dataset_rules import classify_tindakan

    return classify_tindakan(rec.get("tindakan"))


def is_bebas(rec: dict) -> bool:
    """Bebas = nilai Tindakan tepat 'Bebas' (atau 'BEBAS DENGAN AMARAN' jika wujud)
    atau tarikh_dibebaskan diisi. Tiada andaian Bebas = BEBAS DENGAN AMARAN."""
    info = _tindakan_info(rec)
    if info["status"] == "Perlu Semakan Data":
        return bool(rec.get("tarikh_dibebaskan"))
    return info["kod"] in ("BEBAS", "BEBAS DENGAN AMARAN") or bool(rec.get("tarikh_dibebaskan"))


def status_semasa(rec: dict) -> str:
    info = _tindakan_info(rec)
    if info["status"] == "Perlu Semakan Data":
        return "PERLU SEMAKAN DATA"
    return "SUDAH BEBAS" if is_bebas(rec) else "DALAM TAHANAN"


def is_urgent(rec: dict) -> bool:
    """Hanya kes belum muktamad yang tamat <= 3 hari / tertunggak."""
    if _tindakan_info(rec)["status"] != "Belum Muktamad":
        return False
    dl = days_left(rec)
    return dl is not None and dl <= 3


def has_rayuan(rec: dict) -> bool:
    from ikawal.dataset_rules import is_catatan_dna_rayuan

    return is_catatan_dna_rayuan(rec.get("catatan"), rec.get("surat_rayuan"))


def dup_key(rec: dict) -> str:
    """Reference used for duplicate detection: the reman number, falling back
    to name + file number when the reman number is missing."""
    reman = (rec.get("nombor_reman") or "").strip().upper()
    if reman:
        return reman
    nama = (rec.get("nama") or "").strip().upper()
    fail = (rec.get("nombor_fail") or "").strip().upper()
    return f"{nama}|{fail}" if (nama or fail) else ""


def _slug(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


# Penapis kategori tetap; selebihnya dicocokkan dengan nilai depot sebenar.
_FILTER_CATEGORIES = {"semua", "", "urgent", "rayuan", "bebas"}


def filtered_records(records, f_filter, f_search, f_officer, f_sort):
    def keep(r):
        if f_officer and ((r.get("pegawai") or "").strip() or "(Tiada Pegawai)") != f_officer:
            return False
        if f_filter == "urgent" and not is_urgent(r):
            return False
        if f_filter not in _FILTER_CATEGORIES:
            # Padanan depot dinamik (cth ?filter=papar atau ?filter=depot:papar).
            target = f_filter[6:] if f_filter.startswith("depot:") else f_filter
            if _slug(r.get("depot")) != _slug(target):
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
        "depot": distinct("depot"),
        "warganegara": distinct("warganegara"),
        "kesalahan": distinct("jenis_kesalahan"),
        "jantina": distinct("jantina"),
        "bangsa": distinct("bangsa"),
        "pegawai": pegawai(),
        "tindakan": distinct("tindakan"),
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
        "tindakan": g("tindakan"),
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
        if f.get("tindakan") and (rec.get("tindakan") or "").strip().lower() != f["tindakan"].strip().lower():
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
        "Tindakan: " + (f.get("tindakan") or "Semua"),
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
    form_user = ""
    if request.method == "POST":
        form_user = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        db = get_db()
        ensure_users_table(db)
        acc, error = authenticate_user(db, form_user, password)
        if acc:
            session.permanent = True
            session["role"] = UI_TO_ROLE.get(acc["role"], "boss")
            session["name"] = acc["name"]
            session["username"] = acc["username"]
            session["user_id"] = acc["id"]
            audit("Log masuk", acc["name"])
            return redirect(url_for("app_shell"))
    sso = AUTH_MODE == "both" or bool(os.environ.get("SSO_LOGIN_URL"))
    return render_template(
        "login.html", error=error, sso=sso, username=form_user,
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


# ----------------------------------------------------------------------------
# User management API (Senarai Pengguna) — same table used by /login
# ----------------------------------------------------------------------------
def _as_bool(value, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    s = str(value).strip().lower()
    if s in ("1", "true", "ya", "yes", "aktif", "on"):
        return True
    if s in ("0", "false", "tidak", "no", "nyahaktif", "off"):
        return False
    return default


def _admin_api_guard():
    if session.get("role") != "staff":
        return jsonify({"error": "Hanya Admin boleh mengurus akaun pengguna."}), 403
    return None


@app.route("/api/users", methods=["GET"])
@login_required
def api_users_list():
    guard = _admin_api_guard()
    if guard:
        return guard
    db = get_db()
    ensure_users_table(db)
    rows = db.execute("SELECT * FROM users").fetchall()
    users = [serialize_user(r) for r in rows]
    order = {"ADMIN": 0, "PENYELIA": 1, "PEGAWAI": 2}
    users.sort(key=lambda u: (order.get(u["role"], 9), u["name"], u["username"]))
    return jsonify({"users": users})


@app.route("/api/pegawai", methods=["GET"])
@login_required
def api_pegawai_list():
    db = get_db()
    ensure_users_table(db)
    officers = list_officers(db)
    linked = {}
    for r in db.execute(
        "SELECT username, pegawai_id FROM users WHERE pegawai_id IS NOT NULL AND pegawai_id <> ''"
    ).fetchall():
        linked[r["pegawai_id"]] = r["username"]
    for off in officers:
        off["has_account"] = off["id"] in linked
        off["account_username"] = linked.get(off["id"])
    return jsonify({"officers": officers})


@app.route("/api/users", methods=["POST"])
@login_required
def api_users_create():
    guard = _admin_api_guard()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    db = get_db()
    ensure_users_table(db)

    role = normalize_role_ui(data.get("role"))
    if not role:
        return jsonify({"error": "Peranan tidak sah."}), 400
    source = "pegawai" if str(data.get("source") or "").strip().lower() == "pegawai" else "manual"
    active = _as_bool(data.get("active"), True)

    username = normalize_username_input(data.get("username"))
    err = validate_username_format(username)
    if err:
        return jsonify({"error": err}), 400
    if db.execute("SELECT 1 FROM users WHERE username_norm=?", (username,)).fetchone():
        return jsonify({"error": "Nama pengguna sudah digunakan oleh akaun lain."}), 409

    pw = data.get("password")
    if pw is None or not str(pw).strip():
        return jsonify({"error": "Kata laluan wajib diisi untuk pengguna baharu."}), 400

    pegawai_id = None
    jawatan = ""
    if source == "pegawai":
        off = find_officer(db, data.get("pegawai_id"))
        if not off:
            return jsonify({"error": "Sila pilih pegawai daripada Senarai Pegawai."}), 400
        linked = db.execute(
            "SELECT username FROM users WHERE pegawai_id=? AND pegawai_id <> ''",
            (off["id"],),
        ).fetchone()
        if linked:
            return jsonify({
                "error": f"Pegawai ini sudah ada akaun (nama pengguna: {linked['username']})."
            }), 409
        pegawai_id = off["id"]
        name = clean_person_name(off["name"])
        jawatan = clean_label(off.get("jawatan") or data.get("jawatan") or "")
    else:
        name = clean_person_name(data.get("name"))
        if not name:
            return jsonify({"error": "Nama penuh wajib diisi."}), 400
        jawatan = clean_label(data.get("jawatan"))

    uid = "u" + uuid.uuid4().hex[:10]
    ts = now_ts()
    db.execute(
        "INSERT INTO users (id, username, username_norm, name, role, active, source, "
        "pegawai_id, jawatan, password_hash, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            uid, username, username, name, role, 1 if active else 0, source,
            pegawai_id, jawatan, generate_password_hash(str(pw)), ts, ts,
        ),
    )
    db.commit()
    audit("Tambah pengguna", f"{username} ({role})")
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return jsonify({"ok": True, "user": serialize_user(row)}), 201


@app.route("/api/users/<uid>", methods=["PUT", "PATCH"])
@login_required
def api_users_update(uid):
    guard = _admin_api_guard()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    db = get_db()
    ensure_users_table(db)
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return jsonify({"error": "Pengguna tidak dijumpai."}), 404
    acc = dict(row)

    new_role = normalize_role_ui(data.get("role")) if "role" in data else acc["role"]
    if not new_role:
        return jsonify({"error": "Peranan tidak sah."}), 400
    new_active = _as_bool(data.get("active"), bool(acc["active"])) if "active" in data else bool(acc["active"])

    self_edit = (
        (session.get("user_id") and session.get("user_id") == uid)
        or normalize_username_input(session.get("username")) == acc["username_norm"]
    )
    if self_edit and (new_role != acc["role"] or new_active != bool(acc["active"])):
        return jsonify({"error": "Tidak boleh ubah peranan atau status akaun sendiri."}), 400
    if (
        acc["role"] == "ADMIN" and acc["active"]
        and (new_role != "ADMIN" or not new_active)
        and _active_admin_count(db, exclude_id=uid) <= 0
    ):
        return jsonify({"error": "Tidak boleh nyahaktif atau turunkan satu-satunya Admin."}), 400

    username = acc["username"]
    username_norm = acc["username_norm"]
    if "username" in data and data.get("username") is not None:
        new_norm = normalize_username_input(data.get("username"))
        if new_norm != username_norm:
            err = validate_username_format(new_norm)
            if err:
                return jsonify({"error": err}), 400
            dup = db.execute(
                "SELECT 1 FROM users WHERE username_norm=? AND id != ?",
                (new_norm, uid),
            ).fetchone()
            if dup:
                return jsonify({"error": "Nama pengguna sudah digunakan oleh akaun lain."}), 409
            username = new_norm
            username_norm = new_norm

    name = acc["name"]
    jawatan = acc["jawatan"] or ""
    if acc["source"] == "pegawai":
        # Nama penuh pengguna dari Senarai Pegawai kekal ikut dataset.
        if acc.get("pegawai_id"):
            off = find_officer(db, acc["pegawai_id"])
            if off:
                name = clean_person_name(off["name"])
                jawatan = clean_label(off.get("jawatan") or jawatan)
    else:
        if "name" in data and data.get("name") is not None:
            new_name = clean_person_name(data.get("name"))
            if not new_name:
                return jsonify({"error": "Nama penuh wajib diisi."}), 400
            name = new_name
        if "jawatan" in data and data.get("jawatan") is not None:
            jawatan = clean_label(data.get("jawatan"))

    pw_hash = acc["password_hash"] or ""
    legacy_salt = acc.get("legacy_salt")
    legacy_hash = acc.get("legacy_hash")
    legacy_algo = acc.get("legacy_algo")
    if data.get("password") is not None and str(data.get("password")) != "":
        pw_raw = str(data.get("password"))
        if not pw_raw.strip():
            return jsonify({"error": "Kata laluan baharu tidak boleh kosong."}), 400
        pw_hash = generate_password_hash(pw_raw)
        legacy_salt = legacy_hash = legacy_algo = None

    db.execute(
        "UPDATE users SET username=?, username_norm=?, name=?, role=?, active=?, "
        "jawatan=?, password_hash=?, legacy_salt=?, legacy_hash=?, legacy_algo=?, "
        "updated_at=? WHERE id=?",
        (
            username, username_norm, name, new_role, 1 if new_active else 0,
            jawatan, pw_hash, legacy_salt, legacy_hash, legacy_algo, now_ts(), uid,
        ),
    )
    db.commit()
    if self_edit:
        session["username"] = username
        session["name"] = name
        session["role"] = UI_TO_ROLE.get(new_role, session.get("role"))
    audit("Kemaskini pengguna", f"{username} ({new_role})")
    updated = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return jsonify({"ok": True, "user": serialize_user(updated)})


@app.route("/api/users/<uid>", methods=["DELETE"])
@login_required
def api_users_delete(uid):
    guard = _admin_api_guard()
    if guard:
        return guard
    db = get_db()
    ensure_users_table(db)
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return jsonify({"error": "Pengguna tidak dijumpai."}), 404
    acc = dict(row)
    self_edit = (
        (session.get("user_id") and session.get("user_id") == uid)
        or normalize_username_input(session.get("username")) == acc["username_norm"]
    )
    if self_edit:
        return jsonify({"error": "Tidak boleh padam akaun sendiri."}), 400
    if acc["role"] == "ADMIN" and acc["active"] and _active_admin_count(db, exclude_id=uid) <= 0:
        return jsonify({"error": "Tidak boleh padam satu-satunya Admin."}), 400
    db.execute("DELETE FROM users WHERE id=?", (uid,))
    db.commit()
    audit("Padam pengguna", acc["username"])
    return jsonify({"ok": True})


@app.route("/api/users/sync-legacy", methods=["POST"])
@login_required
def api_users_sync_legacy():
    """Import akaun lama dari localStorage (sekali sahaja, idempotent)."""
    guard = _admin_api_guard()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    legacy = data.get("users")
    if not isinstance(legacy, list):
        return jsonify({"error": "Format akaun lama tidak sah."}), 400
    db = get_db()
    ensure_users_table(db)
    officers = {clean_person_name(o["name"]): o for o in list_officers(db)}
    linked_ids = {
        r["pegawai_id"] for r in db.execute(
            "SELECT pegawai_id FROM users WHERE pegawai_id IS NOT NULL AND pegawai_id <> ''"
        ).fetchall()
    }
    imported = 0
    skipped = 0
    for item in legacy[:500]:
        if not isinstance(item, dict):
            skipped += 1
            continue
        username_raw = str(item.get("username") or "").strip()
        if not username_raw:
            skipped += 1
            continue
        username_norm = username_raw.lower()
        if db.execute("SELECT 1 FROM users WHERE username_norm=?", (username_norm,)).fetchone():
            skipped += 1
            continue
        role = normalize_role_ui(item.get("role")) or "PEGAWAI"
        active = 1 if _as_bool(item.get("active"), True) else 0
        name_raw = clean_person_name(item.get("name") or "") or username_raw
        off = officers.get(name_raw)
        source = "manual"
        pegawai_id = None
        jawatan = ""
        name = name_raw
        if off and off["id"] not in linked_ids:
            source = "pegawai"
            pegawai_id = off["id"]
            name = clean_person_name(off["name"])
            jawatan = clean_label(off.get("jawatan") or "")
            linked_ids.add(pegawai_id)
        salt = str(item.get("salt") or "")
        lhash = str(item.get("hash") or "")
        lalgo = str(item.get("algo") or "sha256").strip().lower()
        if lalgo not in ("sha256", "fb"):
            lalgo = "sha256"
        if not lhash:
            salt = ""
            lalgo = ""
        ts = now_ts()
        db.execute(
            "INSERT INTO users (id, username, username_norm, name, role, active, source, "
            "pegawai_id, jawatan, password_hash, legacy_salt, legacy_hash, legacy_algo, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "u" + uuid.uuid4().hex[:10], username_raw, username_norm, name, role,
                active, source, pegawai_id, jawatan, "", salt or None,
                lhash or None, lalgo or None, ts, ts,
            ),
        )
        imported += 1
    db.commit()
    if imported:
        audit("Import akaun lama", f"{imported} akaun")
    return jsonify({"ok": True, "imported": imported, "skipped": skipped})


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
    # Semua kiraan jantina/depot dijana daripada nilai unik data semasa.
    jantina_counts = count_by(records, "jantina")
    depot_aktif = count_by(active, "depot")
    depot_all = count_by(records, "depot")
    stats = {
        "total": len(active),
        "urgent": sum(1 for r in active if is_urgent(r)),
        "bebas": sum(1 for r in records if is_bebas(r)),
        "total_all": len(records),
        "jantina": {k: sum(1 for r in active if r.get("jantina") == k) for k in jantina_counts},
        "depots": depot_aktif,
    }
    for j, n in jantina_counts.items():
        stats[_slug(j) or "jantina"] = sum(1 for r in active if r.get("jantina") == j)
    counts = {
        "semua": len(records),
        "urgent": sum(1 for r in records if is_urgent(r)),
        "rayuan": sum(1 for r in records if has_rayuan(r)),
        "bebas": sum(1 for r in records if is_bebas(r)),
        "depots": depot_all,
    }
    for d, n in depot_all.items():
        counts[_slug(d) or "depot"] = n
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


@app.route("/api/sync/records")
@login_required
def api_sync_records():
    """Rekod penuh terus daripada jadual ``records`` (sumber kebenaran DB).

    Digunakan oleh UI utama (``app.html``) apabila dilayan oleh Flask supaya
    paparan, senarai pilihan dan enjin klien menggunakan dataset semasa
    ``ikawal.db`` dan bukan salinan localStorage/DEFAULT_DATA yang lapuk.
    """
    db = get_db()
    rows = [row_to_dict(r) for r in db.execute("SELECT * FROM records ORDER BY created_at").fetchall()]
    latest = ""
    for r in rows:
        ts = str(r.get("updated_at") or r.get("created_at") or "")
        if ts > latest:
            latest = ts
    return jsonify({"ok": True, "count": len(rows), "updated_at": latest, "records": rows})


@app.route("/api/surat-pengesahan/records")
@login_required
def api_surat_pengesahan_records():
    """Rekod untuk modul Cetak Surat Pengesahan (Surat ke Depot) sahaja.

    Pegawai biasa (role ``boss``) hanya menerima rekod fail sendiri
    menggunakan padanan nama yang sama seperti Dashboard "Fail Saya" asal
    (nama akaun ternormal sama dengan ``records.pegawai``). Admin/Penyelia
    menerima semua rekod. Modul lain menggunakan endpoint penuh seperti biasa.
    """
    db = get_db()
    rows = [row_to_dict(r) for r in db.execute("SELECT * FROM records ORDER BY created_at").fetchall()]
    scope = current_officer_scope(db)
    scoped = rows if not scope["restricted"] else [
        r for r in rows if record_in_officer_scope(r, scope)
    ]
    return jsonify({
        "ok": True,
        "count": len(scoped),
        "records": scoped,
        "officer": {
            "restricted": bool(scope["restricted"]),
            "name": scope.get("officer_name") or None,
        },
    })


@app.route("/api/options")
@login_required
def api_options():
    """Distinct filter options for the Laporan PDF custom report."""
    db = get_db()
    rows = [row_to_dict(r) for r in db.execute("SELECT * FROM records").fetchall()]
    return jsonify(report_options(rows))


def _dup_nombor_fail(db, nombor_fail, exclude_id=None) -> bool:
    v = str("" if nombor_fail is None else nombor_fail).strip().upper()
    if not v:
        return False
    if exclude_id:
        rows = db.execute(
            "SELECT nombor_fail FROM records WHERE id != ?", (exclude_id,)
        ).fetchall()
    else:
        rows = db.execute("SELECT nombor_fail FROM records").fetchall()
    return any(str(r["nombor_fail"] or "").strip().upper() == v for r in rows)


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
    db = get_db()
    if _dup_nombor_fail(db, rec["nombor_fail"]):
        return jsonify({"error": "Nombor Fail ini sudah wujud."}), 400
    rec["id"] = "r" + uuid.uuid4().hex[:10]
    _insert_record(db, rec)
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
    db = get_db()
    exists = db.execute(
        "SELECT id, nombor_fail, pegawai FROM records WHERE id=?", (rid,)
    ).fetchone()
    if not exists:
        return jsonify({"error": "Rekod tidak dijumpai."}), 404
    old_nf = str(exists["nombor_fail"] or "").strip().upper()
    new_nf = str(rec["nombor_fail"] or "").strip().upper()
    if new_nf and new_nf != old_nf and _dup_nombor_fail(db, new_nf, rid):
        return jsonify({"error": "Nombor Fail ini sudah wujud."}), 400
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
        "SELECT id, nama, nombor_reman, nombor_fail, tarikh_masuk, catatan, pegawai FROM records"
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
        "SELECT id, nama, nombor_reman, nombor_fail, tarikh_masuk, surat_rayuan, pegawai FROM records"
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

    jantina = s("jantina")
    if jantina and jantina not in ("Lelaki", "Perempuan"):
        jantina = norm_jantina(jantina) or jantina
    rec = {
        "nama": s("nama"),
        "jantina": jantina,
        "umur": umur_val,
        "bangsa": s("bangsa"),
        "warganegara": s("warganegara"),
        "jenis_kesalahan": s("jenis_kesalahan"),
        "nombor_reman": s("nombor_reman"),
        "nombor_fail": s("nombor_fail"),
        "depot": norm_depot(s("depot")) or s("depot"),
        "pegawai": s("pegawai"),
        "tarikh_tamat_reman": to_iso_date(s("tarikh_tamat_reman")),
        "tindakan": norm_tindakan(s("tindakan"), s("tindakan_other") or s("catatan")),
        "surat_rayuan": s("surat_rayuan"),
        "tarikh_dibebaskan": "",
        "cara_bebas": "",
        "tarikh_masuk": to_iso_date(s("tarikh_masuk")),
        "dokumen": s("dokumen"),
        "catatan": s("catatan"),
    }
    if rec["tindakan"] == "Bebas":
        rec["tarikh_dibebaskan"] = to_iso_date(s("tarikh_dibebaskan"))
        rec["cara_bebas"] = s("cara_bebas")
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


def import_record_from_row(row: dict) -> dict:
    """Normalise one parsed Excel row (camelCase from browser or snake_case)
    into the canonical ``records`` shape stored in SQLite."""
    def raw(*keys):
        for key in keys:
            if key in row and row[key] is not None:
                return row[key]
        return ""

    def text(value) -> str:
        return "" if value is None else str(value).strip()

    def note(value) -> str:
        return str("" if value is None else value).replace("\r\n", "\n").replace("\r", "\n").strip()

    jantina_raw = text(raw("jantina"))
    umur_raw = raw("umur")
    tindakan = norm_tindakan(text(raw("tindakan")))
    rec = {
        "nama": text(raw("nama")),
        "jantina": norm_jantina(jantina_raw) or jantina_raw,
        "umur": clean_umur(umur_raw),
        "bangsa": norm_bangsa(text(raw("bangsa"))),
        "warganegara": norm_negara(text(raw("warganegara"))),
        "jenis_kesalahan": text(raw("jenis_kesalahan", "kesalahan")),
        "nombor_reman": text(raw("nombor_reman", "noReman")),
        "nombor_fail": text(raw("nombor_fail", "nomborFail")),
        "depot": norm_depot(text(raw("depot"))),
        "pegawai": text(raw("pegawai")),
        "tarikh_tamat_reman": to_iso_date(raw("tarikh_tamat_reman", "tarikhTamat")),
        "tindakan": tindakan,
        "surat_rayuan": norm_rayuan(text(raw("surat_rayuan", "suratRayuan"))),
        "tarikh_dibebaskan": to_iso_date(raw("tarikh_dibebaskan", "tarikhDibebaskan")),
        "cara_bebas": norm_cara_bebas(text(raw("cara_bebas", "caraBebas"))),
        "tarikh_masuk": to_iso_date(raw("tarikh_masuk", "tarikhMasuk")),
        "dokumen": text(raw("dokumen")),
        "catatan": note(raw("catatan")),
    }
    if rec["umur"] == "":
        rec["umur"] = None
    if rec["tindakan"] != "Bebas":
        rec["tarikh_dibebaskan"] = ""
        rec["cara_bebas"] = ""
    return rec


def import_dup_key(rec: dict) -> str:
    """Stable duplicate key for Excel uploads.

    The same prisoner can legitimately share a No. Reman with another person,
    so identity combines No. Reman with the name. Rows without a No. Reman use
    name + file number. This keeps a re-uploaded file from multiplying rows
    without dropping different people who share a reman number.
    """
    reman = str(rec.get("nombor_reman") or "").strip().upper()
    nama = str(rec.get("nama") or "").strip().upper()
    fail = str(rec.get("nombor_fail") or "").strip().upper()
    if reman:
        return f"{reman}|{nama}"
    return f"{nama}|{fail}" if (nama or fail) else ""


def _apply_import(db: sqlite3.Connection, mode: str, records: list[dict],
                  dup_mode: str = "skip") -> dict:
    """Persist an import atomically (single SQLite transaction)."""
    result = {
        "added": 0, "replaced": 0, "skipped": 0, "saved": 0,
        "count": 0, "warnings": [],
    }
    if mode == "replace":
        deduped: list[dict] = []
        seen: set[str] = set()
        for rec in records:
            key = import_dup_key(rec)
            if key and key in seen:
                result["skipped"] += 1
                continue
            if key:
                seen.add(key)
            deduped.append(rec)
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM records")
            for rec in deduped:
                row = dict(rec)
                row["id"] = "r" + uuid.uuid4().hex[:10]
                _insert_record(db, row)
            db.commit()
        except Exception:
            db.rollback()
            raise
        result["added"] = len(deduped)
        result["saved"] = len(deduped)
        result["count"] = len(deduped)
        if result["skipped"]:
            result["warnings"].append(
                f"{result['skipped']} baris duplikat dalam fail dilangkau."
            )
        return result

    # append mode: compare against persisted records and rows already seen.
    existing = [row_to_dict(r) for r in db.execute("SELECT * FROM records").fetchall()]
    by_key: dict[str, dict] = {}
    for rec in existing:
        key = import_dup_key(rec)
        if key and key not in by_key:
            by_key[key] = rec

    inserts: list[dict] = []
    updates: list[tuple[str, dict]] = []
    replaced_ids: set[str] = set()
    seen_incoming: set[str] = set()
    for rec in records:
        key = import_dup_key(rec)
        if key and key in seen_incoming:
            result["skipped"] += 1
            continue
        if key:
            seen_incoming.add(key)
        existing_rec = by_key.get(key) if key else None
        if existing_rec is not None:
            if dup_mode == "skip":
                result["skipped"] += 1
                continue
            if dup_mode == "replace":
                rid = str(existing_rec.get("id") or "")
                updates.append((rid, rec))
                if rid and rid not in replaced_ids:
                    replaced_ids.add(rid)
                    result["replaced"] += 1
                updated = dict(rec)
                updated["id"] = rid
                by_key[key] = updated
                continue
            result["skipped"] += 1
            continue
        inserts.append(rec)

    try:
        db.execute("BEGIN IMMEDIATE")
        for rid, rec in updates:
            sets = ",".join(f"{f}=?" for f in REC_FIELDS)
            values = [rec.get(f) for f in REC_FIELDS] + [now_ts(), rid]
            db.execute(f"UPDATE records SET {sets}, updated_at=? WHERE id=?", values)
        for rec in inserts:
            row = dict(rec)
            row["id"] = "r" + uuid.uuid4().hex[:10]
            _insert_record(db, row)
        db.commit()
    except Exception:
        db.rollback()
        raise

    result["added"] = len(inserts)
    result["saved"] = len(inserts) + len(replaced_ids)
    result["count"] = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    if result["skipped"]:
        result["warnings"].append(
            f"{result['skipped']} rekod duplikat (No. Reman + Nama sama) dilangkau."
        )
    return result


def _backup_db_after_import(reason: str = "import") -> str:
    """Best-effort full SQLite snapshot after a successful upload."""
    candidates = []
    env_dir = os.environ.get("IKAWAL_BACKUP_DIR", "").strip()
    if env_dir:
        candidates.append(env_dir)
    candidates.append(os.path.join(REPO_ROOT, ".local", "backups"))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups"))
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    for base in candidates:
        try:
            os.makedirs(base, exist_ok=True)
            dest = os.path.join(base, f"auto_{reason}_{stamp}.db")
            seq = 1
            while os.path.exists(dest):
                dest = os.path.join(base, f"auto_{reason}_{stamp}_{seq}.db")
                seq += 1
            src = sqlite3.connect(DB_PATH)
            dst = sqlite3.connect(dest)
            try:
                with dst:
                    src.backup(dst)
            finally:
                dst.close()
                src.close()
            return dest
        except Exception:  # noqa: BLE001
            continue
    return ""


@app.route("/api/import", methods=["POST"])
@login_required
def api_import():
    if not can("upload"):
        return jsonify({"error": "Peranan anda tiada akses muat naik."}), 403

    if request.is_json:
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode") or "replace").strip().lower()
        if mode not in ("replace", "append"):
            return jsonify({"error": "Mod import tidak sah."}), 400
        dup_mode = str(data.get("dupMode") or "skip").strip().lower()
        if dup_mode not in ("skip", "replace", "autofix"):
            dup_mode = "skip"
        filename = os.path.basename(str(data.get("filename") or "upload.xlsx"))[:255]
        raw_rows = data.get("rows")
        if not isinstance(raw_rows, list) or not raw_rows:
            return jsonify({"error": "Tiada baris data untuk diimport."}), 400
        records: list[dict] = []
        invalid = 0
        for raw_row in raw_rows:
            if not isinstance(raw_row, dict):
                invalid += 1
                continue
            rec = import_record_from_row(raw_row)
            if not rec["nama"] and not rec["nombor_fail"]:
                invalid += 1
                continue
            records.append(rec)
        if not records:
            return jsonify({"error": "Tiada rekod sah ditemui dalam fail."}), 400
        db = get_db()
        try:
            result = _apply_import(db, mode, records, dup_mode)
        except Exception as exc:  # noqa: BLE001
            return jsonify({"error": f"Gagal menyimpan ke pangkalan data: {exc}"}), 500
        if invalid:
            result["warnings"].append(f"{invalid} baris tidak sah dilangkau.")
        _invalidate_derived_caches()
        backup_path = _backup_db_after_import(mode)
        detail = (
            f"{filename} \u00b7 mod {mode.upper()} \u00b7 "
            f"{result['saved']} rekod disimpan \u00b7 jumlah DB {result['count']}"
        )
        if result["replaced"]:
            detail += f" \u00b7 {result['replaced']} diganti"
        if result["skipped"]:
            detail += f" \u00b7 {result['skipped']} duplikat dilangkau"
        audit("Muat naik fail", detail)
        result.update({
            "ok": True, "mode": mode, "filename": filename,
            "backup_path": backup_path, "report": {"total": result["saved"]},
        })
        return jsonify(result)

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
    try:
        result = _apply_import(db, "replace", records)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"Gagal menyimpan ke pangkalan data: {exc}"}), 500
    _invalidate_derived_caches()
    backup_path = _backup_db_after_import("replace")
    detail = f"{up.filename} \u00b7 {result['saved']} rekod disimpan"
    if result["skipped"]:
        detail += f" \u00b7 {result['skipped']} duplikat dilangkau"
    audit("Muat naik fail", detail)
    result.update({
        "ok": True, "mode": "replace", "filename": up.filename,
        "backup_path": backup_path, "report": report,
    })
    return jsonify(result)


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

    # KPI boxes — semua pecahan jantina/depot dijana daripada nilai unik data.
    kpis = [("Total Tahanan", len(records))]
    jantina_counts = count_by(records, "jantina")
    for j, n in sorted(jantina_counts.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        kpis.append((str(j), n))
    for d, n in sorted(count_by(records, "depot").items(), key=lambda kv: (-kv[1], str(kv[0]))):
        kpis.append(("Depot " + str(d), n))
    kpis.append(("Reman < 3 Hari", sum(1 for r in records if is_urgent(r))))
    gap = 9
    ncols = max(len(kpis), 1)
    bw = (W - 68 - gap * (ncols - 1)) / ncols
    kpi_row = [TableCell(str(v), k.upper()) for k, v in kpis]
    kpi_tbl = Table([kpi_row], colWidths=[bw] * ncols)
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

    kpis = [("Jumlah Dijumpai", len(subset))]
    for j, n in sorted(count_by(subset, "jantina").items(), key=lambda kv: (-kv[1], str(kv[0]))):
        kpis.append((str(j), n))
    for d, n in sorted(count_by(subset, "depot").items(), key=lambda kv: (-kv[1], str(kv[0]))):
        kpis.append(("Depot " + str(d), n))
    kpis.append(("Reman < 3 Hari", sum(1 for r in subset if is_urgent(r))))
    kpis.append(("Sudah Bebas", sum(1 for r in subset if is_bebas(r))))
    gap = 8
    ncols = max(len(kpis), 1)
    bw = (W - 68 - gap * (ncols - 1)) / ncols
    kpi_row = [TableCell(str(v), k.upper()) for k, v in kpis]
    kpi_tbl = Table([kpi_row], colWidths=[bw] * ncols)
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
