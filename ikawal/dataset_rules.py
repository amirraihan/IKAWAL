"""Peraturan yang dijana terus daripada dataset semasa (``ikawal.db``).

Tiada senarai dummy / andaian nilai Tindakan. Semua klasifikasi, senarai pilihan
dan isu data dibaca daripada nilai sebenar rekod. Modul ini tulen Python (tiada
Pandas) supaya boleh digunakan oleh lapisan ingest, enjin, API dan laporan.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

# ---------------------------------------------------------------------------
# Status Tindakan
# ---------------------------------------------------------------------------
STATUS_MUKTAMAD = "Muktamad"
STATUS_BELUM = "Belum Muktamad"
STATUS_SEMAK = "Perlu Semakan Data"
KOD_SEMAK = "PERLU SEMAKAN DATA"
WORKLIST_SELESAI = "Selesai, Tutup Fail"
WORKLIST_SEMAK = "Perlu Semakan Data"
WORKLIST_PRIORITY_STR = "Keutamaan Kerja (Belum Muktamad)"

# Kata kunci struktur bagi nilai Tindakan yang wujud dalam register.
_PENDING_TOKENS = ("SAMBUNG", "BELUM", "PENDING", "DNA", "RAYUAN", "TANGGUH", "TANGGAH", "LANJUT")
_FINAL_TOKENS = ("USIR", "BEBAS", "BATAL", "DEPORT", "BLI", "RAI")


def _txt(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _norm(value: Any) -> str:
    return _txt(value).upper()


def classify_tindakan(value: Any) -> dict[str, Any]:
    """Klasifikasikan satu nilai Tindakan tanpa andaian nilai penuh.

    - Nilai tepat dikekalkan dalam ``value`` (cth ``Usir``, ``Bebas``,
      ``Sambung Reman``, ``Chen``).
    - ``Bebas`` kekal ``BEBAS``; hanya ``BEBAS DENGAN AMARAN`` jika frasa penuh
      itu sendiri wujud dalam nilai Tindakan. Singkatan (cth ``BDA``) tidak
      sekali-kali direka.
    - Nilai tidak dikenali (cth ``Chen``) -> ``Perlu Semakan Data`` dan
      dikecualikan daripada skor.
    """
    raw = _txt(value)
    up = raw.upper()

    def _out(status: str, kod: str, ringkas: str, muktamad: bool) -> dict[str, Any]:
        return {
            "value": raw,
            "status": status,
            "muktamad": muktamad,
            "kod": kod,
            "ringkas": ringkas,
            "perlu_semakan": status == STATUS_SEMAK,
        }

    if not up:
        return _out(STATUS_BELUM, "BELUM MUKTAMAD", "Belum Muktamad", False)

    if any(tok in up for tok in _PENDING_TOKENS) and not any(tok in up for tok in ("USIR", "BEBAS", "BATAL")):
        return _out(STATUS_BELUM, "BELUM MUKTAMAD", "Belum Muktamad", False)

    if "BATAL" in up:
        return _out(STATUS_MUKTAMAD, "BATAL PAS", "Muktamad", True)

    if "BEBAS" in up:
        if "AMARAN" in up:
            return _out(STATUS_MUKTAMAD, "BEBAS DENGAN AMARAN", "Muktamad", True)
        return _out(STATUS_MUKTAMAD, "BEBAS", "Muktamad", True)

    if "USIR" in up or re.search(r"\b(USR|USI|DEPORT)\b", up) or "BLI" in up or "RAI" in up:
        if "BLI" in up:
            return _out(STATUS_MUKTAMAD, "USIR + BLI", "Muktamad", True)
        if "RAI" in up:
            return _out(STATUS_MUKTAMAD, "USIR + RAI", "Muktamad", True)
        return _out(STATUS_MUKTAMAD, "USIR", "Muktamad", True)

    return _out(STATUS_SEMAK, KOD_SEMAK, "Perlu Semakan Data", False)


def is_catatan_dna_rayuan(catatan: Any, surat_rayuan: Any = None) -> bool:
    """Faktor DNA/rayuan dibaca daripada CATATAN + SURAT RAYUAN (bukan kolum kosong)."""
    c = _norm(catatan)
    s = _norm(surat_rayuan)
    if s and s not in {"TIADA", "-", "NIL", "TIDAK", "NO", "TIDAK ADA"}:
        return True
    return any(tok in c for tok in ("DNA", "RAYUAN", "TANGGUH", "TANGGAH"))


def is_rayuan_surat(surat_rayuan: Any) -> bool:
    return is_catatan_dna_rayuan("", surat_rayuan)


def parse_date(value: Any) -> date | None:
    if value in (None, "", "NaT", "None"):
        return None
    if isinstance(value, date):
        return value
    raw = str(value).strip()[:10]
    for sep in ("-", "/"):
        parts = raw.split(sep)
        if len(parts) == 3 and len(parts[0]) == 4:
            try:
                return date(int(parts[0]), int(parts[1]), int(parts[2]))
            except ValueError:
                return None
    return None


def reman_duration_days(start: Any, end: Any) -> int | None:
    s, e = parse_date(start), parse_date(end)
    if s is None or e is None:
        return None
    return (e - s).days + 1


def date_anomaly_reasons(start: Any, end: Any, ref: date | None = None) -> list[str]:
    """Punca tarikh reman janggal (perlu semakan data)."""
    ref = ref or date.today()
    reasons: list[str] = []
    s, e = parse_date(start), parse_date(end)
    if s is None:
        reasons.append("tarikh_masuk_kosong" if not _txt(start) else "tarikh_masuk_tidak_sah")
    if e is None:
        reasons.append("tarikh_tamat_tidak_sah")
    if s and e:
        if e < s:
            reasons.append("tamat_sebelum_masuk")
        dur = (e - s).days + 1
        if dur > 365:
            reasons.append("tempoh_lebih_365_hari")
        if e.year > ref.year + 1:
            reasons.append("tahun_tamat_janggal")
    return reasons


def is_date_anomalous(start: Any, end: Any, ref: date | None = None) -> bool:
    reasons = date_anomaly_reasons(start, end, ref)
    return any(r in reasons for r in (
        "tamat_sebelum_masuk", "tempoh_lebih_365_hari", "tahun_tamat_janggal",
        "tarikh_tamat_tidak_sah",
    ))


# ---------------------------------------------------------------------------
# Peraturan keseluruhan dataset
# ---------------------------------------------------------------------------
_CAPACITY_SOURCE = "ikawal/config.py depot_capacity (nilai lalai; belum disahkan)"
_CAPACITY_STATUS = "perlu disahkan"


def _unique_counts(rows: list[dict[str, Any]], col: str) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for r in rows:
        v = _txt(r.get(col)) or "(Kosong)"
        counts[v] = counts.get(v, 0) + 1
    return [{"value": k, "count": v} for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))]


def _capacity(rows: list[dict[str, Any]], ref: date) -> tuple[list[dict[str, Any]], int, str, str]:
    try:
        from .config import get_settings
        caps = get_settings().depot_capacity
    except Exception:  # pragma: no cover
        caps = {}

    from .constants import DEPOT_FROM_DISPLAY

    def _depot_key(raw: Any) -> str:
        v = _norm(raw)
        return DEPOT_FROM_DISPLAY.get(v, v)

    head: dict[str, int] = {}
    excluded_anomali = 0
    for r in rows:
        s = r.get("tarikh_masuk")
        e = r.get("tarikh_tamat_reman")
        if is_date_anomalous(s, e, ref):
            excluded_anomali += 1
            continue
        sd, ed = parse_date(s), parse_date(e)
        if sd and ed and sd <= ref <= ed:
            d = _depot_key(r.get("depot"))
            head[d] = head.get(d, 0) + 1
    keys = list(caps.keys())
    for depot in head:
        if depot and depot not in caps:
            keys.append(depot)
    out = []
    for depot in keys:
        cap = caps.get(depot)
        hc = head.get(depot, 0)
        out.append({
            "depot": depot,
            "headcount": hc,
            "capacity": cap,
            "pct": round(hc / cap, 4) if cap else None,
            "source": _CAPACITY_SOURCE if cap else _CAPACITY_SOURCE + " (tiada nilai kapasiti untuk depot ini)",
            "status": _CAPACITY_STATUS,
        })
    return out, excluded_anomali, _CAPACITY_SOURCE, _CAPACITY_STATUS


def build_dataset_rules(rows: list[dict[str, Any]], as_of: date | None = None) -> dict[str, Any]:
    """Bina semua senarai & isu data daripada rekod semasa."""
    ref = as_of or date.today()
    total = len(rows)

    # 1. Nilai Tindakan tepat + klasifikasi
    t_counts: dict[str, int] = {}
    for r in rows:
        v = _txt(r.get("tindakan"))
        t_counts[v] = t_counts.get(v, 0) + 1
    tindakan_values = []
    for value, count in sorted(t_counts.items(), key=lambda kv: (-kv[1], kv[0].lower())):
        info = classify_tindakan(value)
        tindakan_values.append({
            "value": value or "(Kosong)",
            "count": count,
            "status": info["status"],
            "muktamad": info["muktamad"],
            "kod": info["kod"],
            "perlu_semakan": info["perlu_semakan"],
        })

    # 2. Senarai pilihan daripada nilai unik sebenar
    options = {
        col: [x["value"] for x in _unique_counts(rows, col)]
        for col in ("depot", "warganegara", "jantina", "pegawai", "bangsa", "jenis_kesalahan")
    }
    options["tindakan"] = [x["value"] for x in tindakan_values]
    options["tindakan_muktamad"] = [x["value"] for x in tindakan_values if x["muktamad"]]
    options["tindakan_belum_muktamad"] = [
        x["value"] for x in tindakan_values if x["status"] == STATUS_BELUM
    ]
    options["tindakan_perlu_semakan"] = [
        x["value"] for x in tindakan_values if x["status"] == STATUS_SEMAK
    ]
    # Nilai penuh BEBAS DENGAN AMARAN hanya wujud jika ada dalam data
    options["ada_bebas_dengan_amaran"] = any(
        _norm(x["value"]) == "BEBAS DENGAN AMARAN" for x in tindakan_values
    )

    # 3. Kiraan status tindakan
    status_counts = {STATUS_MUKTAMAD: 0, STATUS_BELUM: 0, STATUS_SEMAK: 0}
    for x in tindakan_values:
        status_counts[x["status"]] += x["count"]

    # 4. Isu data / Perlu Semakan Data
    issues: list[dict[str, Any]] = []
    semak_records: list[dict[str, Any]] = []

    review_tindakan = [r for r in rows if classify_tindakan(r.get("tindakan"))["perlu_semakan"]]
    for r in review_tindakan:
        semak_records.append({
            "nombor_reman": r.get("nombor_reman"), "nama": r.get("nama"),
            "depot": r.get("depot"), "tindakan": _txt(r.get("tindakan")),
            "sebab": f"Nilai Tindakan tidak dikenali: {_txt(r.get('tindakan'))}",
        })
    if review_tindakan:
        issues.append({
            "code": "tindakan_tidak_dikenali", "label": "Nilai Tindakan tidak dikenali",
            "count": len(review_tindakan),
            "values": sorted({_txt(r.get("tindakan")) for r in review_tindakan}),
            "records": [r.get("nombor_reman") for r in review_tindakan],
        })

    date_anom = []
    for r in rows:
        reasons = date_anomaly_reasons(r.get("tarikh_masuk"), r.get("tarikh_tamat_reman"), ref)
        if reasons:
            date_anom.append((r, reasons))
            semak_records.append({
                "nombor_reman": r.get("nombor_reman"), "nama": r.get("nama"),
                "depot": r.get("depot"), "tindakan": _txt(r.get("tindakan")),
                "sebab": "Tarikh reman janggal: " + ", ".join(reasons),
            })
    if date_anom:
        reasons_count: dict[str, int] = {}
        for _, rs in date_anom:
            for x in rs:
                reasons_count[x] = reasons_count.get(x, 0) + 1
        issues.append({
            "code": "tarikh_janggal", "label": "Tarikh reman janggal",
            "count": len(date_anom), "reasons": reasons_count,
            "records": [r.get("nombor_reman") for r, _ in date_anom[:50]],
            "records_total": len(date_anom),
        })

    # Kolum yang sentiasa kosong / malar (faktor mati)
    dead_columns = []
    for col in ("tarikh_dibebaskan", "cara_bebas", "surat_rayuan", "dokumen"):
        vals = {_txt(r.get(col)) for r in rows}
        if len(vals) <= 1:
            dead_columns.append({"column": col, "constant_value": next(iter(vals), ""), "distinct": len(vals)})

    if dead_columns:
        issues.append({
            "code": "kolum_mati", "label": "Kolum tiada variasi / sentiasa kosong",
            "count": len(dead_columns),
            "columns": [d["column"] for d in dead_columns],
            "detail": dead_columns,
        })

    # Nilai DNA/rayuan dalam catatan + surat_rayuan
    dna_records = [
        r for r in rows
        if is_catatan_dna_rayuan(r.get("catatan"), r.get("surat_rayuan"))
    ]
    dna_keywords: dict[str, int] = {}
    for r in dna_records:
        c = _norm(r.get("catatan"))
        if "DNA" in c:
            dna_keywords["DNA"] = dna_keywords.get("DNA", 0) + 1
        if "RAYUAN" in c:
            dna_keywords["RAYUAN"] = dna_keywords.get("RAYUAN", 0) + 1

    # Kategori catatan berulang
    repeat_tokens = {"TANGKAP SEMULA": 0, "TAHAN SEMULA": 0, "ULANG": 0, "BERULANG": 0}
    for r in rows:
        c = _norm(r.get("catatan"))
        for tok in repeat_tokens:
            if tok in c:
                repeat_tokens[tok] += 1

    try:
        capacity, cap_excluded, cap_source, cap_status = _capacity(rows, ref)
    except Exception:  # pragma: no cover
        capacity, cap_excluded, cap_source, cap_status = [], 0, _CAPACITY_SOURCE, _CAPACITY_STATUS

    return {
        "source": "ikawal.db / records",
        "record_count": total,
        "as_of": ref.isoformat(),
        "tindakan_values": tindakan_values,
        "tindakan_status_counts": status_counts,
        "options": options,
        "issues": issues,
        "perlu_semakan": semak_records,
        "perlu_semakan_count": len(semak_records),
        "dead_columns": dead_columns,
        "dna_rayuan": {
            "count": len(dna_records),
            "keywords": dna_keywords,
            "records": [r.get("nombor_reman") for r in dna_records],
            "sources": ["catatan", "surat_rayuan"],
        },
        "repeat_tokens": repeat_tokens,
        "capacity": {
            "by_depot": capacity,
            "source": cap_source,
            "status": cap_status,
            "excluded_anomalous_dates": cap_excluded,
            "formula": "pertindihan tarikh (tarikh_masuk <= tarikh_rujukan <= tarikh_tamat_reman), tarikh janggal dikecualikan",
        },
        "worklist_labels": {
            "priority": "Keutamaan Kerja (Belum Muktamad)",
            "closed": WORKLIST_SELESAI,
            "review": WORKLIST_SEMAK,
        },
    }


def enriched_capacity_source() -> dict[str, str]:
    return {"source": _CAPACITY_SOURCE, "status": _CAPACITY_STATUS}
