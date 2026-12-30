"""E6 — Risk scoring: transparent 0-100 priority score with reasons.

Peraturan berasaskan data semasa:
- Kes Tindakan muktamad: skor 0, keutamaan ``Rendah``, kumpulan
  ``Selesai, Tutup Fail`` (tiada skor umur/tempoh).
- Nilai Tindakan tidak dikenali: ``Perlu Semakan Data`` dan dikecualikan
  daripada kiraan skor.
- Kes belum muktamad yang tertunggak: sekurang-kurangnya 60 -> ``Kritikal``.
- Faktor DNA/rayuan dibaca daripada ``catatan`` + ``surat_rayuan``.
- Faktor jurang admin (``admin_gap``) dibuang kerana kolum NO.REMAN/FAIL tidak
  pernah kosong dalam dataset semasa.
"""

from __future__ import annotations

from typing import Any

from ..constants import (
    RISK_LABEL_CUTOFFS, RISK_SCORE_CAP, RISK_WEIGHTS, STD_REMAN_DAYS,
    TINDAKAN_FINAL, TINDAKAN_PENDING, TINDAKAN_REVIEW,
)
from ..dataset_rules import (
    STATUS_SEMAK, WORKLIST_SELESAI, WORKLIST_SEMAK, WORKLIST_PRIORITY_STR,
    is_catatan_dna_rayuan,
)

MODEL_VERSION = "rules-v2-data-derived"

# Skor minimum bagi kes belum muktamad yang reman tertunggak -> Kritikal.
CRITICAL_FLOOR_OVERDUE = 60


def label_for(score: int) -> str:
    for cutoff, label in RISK_LABEL_CUTOFFS:
        if score >= cutoff:
            return label
    return "Rendah"


def score_record(record: dict[str, Any], depot_occupancy_pct: float | None = None) -> dict[str, Any]:
    """Compute (score, label, reasons) for a featured case."""
    kod = record.get("tindakan_kod")
    status = record.get("tindakan_status")
    hari = record.get("hari_berbaki")

    # 1. Nilai Tindakan tidak dikenali -> Perlu Semakan Data (dikecualikan skor)
    if status == STATUS_SEMAK or kod == TINDAKAN_REVIEW or kod == "PERLU SEMAKAN DATA":
        return {
            "risk_score": None,
            "risk_label": "Perlu Semakan Data",
            "risk_reasons": [
                f"Tindakan '{record.get('tindakan') or ''}' tidak dikenali — perlu semakan data "
                "sebelum skor dikira"
            ],
            "worklist_group": WORKLIST_SEMAK,
            "scoring_excluded": True,
        }

    is_final = status == "Muktamad" or kod in TINDAKAN_FINAL

    # 2. Kes muktamad -> tiada keutamaan kerja; Rendah; Selesai, Tutup Fail
    if is_final:
        return {
            "risk_score": 0,
            "risk_label": "Rendah",
            "risk_reasons": [
                f"Kes muktamad (Tindakan: {record.get('tindakan') or kod}) — "
                "tiada skor umur/tempoh"
            ],
            "worklist_group": WORKLIST_SELESAI,
            "scoring_excluded": False,
        }

    # 3. Kes belum muktamad
    score = 0
    reasons: list[str] = []
    not_final = True

    if hari is not None and hari <= 0:
        score += RISK_WEIGHTS["ends_today_or_overdue"]
        reasons.append("Reman tamat hari ini / tertunggak dan TINDAKAN belum muktamad")
    elif hari is not None and 1 <= hari <= 3:
        score += RISK_WEIGHTS["ends_in_1_3_days"]
        reasons.append("Reman tamat dalam 1-3 hari")

    if kod == TINDAKAN_PENDING or not kod:
        score += RISK_WEIGHTS["tindakan_pending"]
        reasons.append("TINDAKAN belum muktamad")

    if record.get("is_dna_rayuan") or is_catatan_dna_rayuan(
        record.get("catatan"), record.get("surat_rayuan")
    ):
        score += RISK_WEIGHTS["dna_rayuan"]
        reasons.append("Terdapat DNA/rayuan dalam CATATAN atau SURAT RAYUAN")

    tempoh = record.get("tempoh_reman")
    if tempoh and tempoh > STD_REMAN_DAYS and tempoh <= 365:
        score += RISK_WEIGHTS["extended_over_14"]
        reasons.append(f"Tempoh reman {tempoh} hari (> {STD_REMAN_DAYS}: kemungkinan lanjutan)")

    if record.get("flag_ulang"):
        score += RISK_WEIGHTS["repeat_case"]
        reasons.append("Kes berulang (tangkap semula / tahan semula)")

    umur = record.get("umur_thn")
    if umur and umur >= 60:
        score += RISK_WEIGHTS["age_60_plus"]
        reasons.append("Umur 60 tahun ke atas (rentan)")

    if depot_occupancy_pct is not None and depot_occupancy_pct >= 0.90:
        score += RISK_WEIGHTS["depot_near_capacity"]
        reasons.append(
            "Depot melebihi 90% kapasiti (sumber kapasiti: tetapan lalai — perlu disahkan)"
        )

    # Override: kes belum muktamad yang tertunggak mesti Kritikal
    if not_final and hari is not None and hari < 0 and score < CRITICAL_FLOOR_OVERDUE:
        score = CRITICAL_FLOOR_OVERDUE
        reasons.append(
            f"Override tertunggak: skor dinaikkan ke {CRITICAL_FLOOR_OVERDUE} (Kritikal)"
        )

    score = min(score, RISK_SCORE_CAP)
    return {
        "risk_score": score,
        "risk_label": label_for(score),
        "risk_reasons": reasons,
        "worklist_group": WORKLIST_PRIORITY_STR,
        "scoring_excluded": False,
    }


# Fairness guard (design table 5.3): these fields must never be scoring inputs.
FORBIDDEN_INPUTS = ("warganegara", "bangsa", "nama", "dokumen")


def apply_score(record: dict[str, Any], depot_occupancy_pct: float | None = None) -> dict[str, Any]:
    """Score in place and return the record."""
    result = score_record(record, depot_occupancy_pct=depot_occupancy_pct)
    record.update(result)
    return record
