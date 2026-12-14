# Tugas: Pilih jenis carta/diagram untuk cetakan Laporan PDF

**Branch:** `fitur-carta-laporan`
**Worktree:** `C:\Users\qaisah\.local\share\opencode\worktree\7c5528\laporan-carta-pdf`

## Matlamat
Dalam **Laporan PDF**, di **bahagian cetak di bawah carta**, tambah pilihan
**jenis-jenis carta & diagram** supaya pengguna boleh **memilih carta mana yang nak dicetak**.

## Keperluan
1. Di UI cetak Laporan PDF, bahagian bawah (di bawah carta), tambah **senarai jenis
   carta/diagram yang boleh dipilih** (checkbox / multi-select) — pengguna pilih mana
   yang hendak dimasukkan ke dalam PDF.
2. **Semua penapis (filter)** hendaklah ada pilihan **"Lain-lain"** — jika nilai tiada
   dalam senarai, pengguna boleh **taip** sendiri.
3. Hanya carta yang dipilih sahaja dijana di dalam PDF (guna laluan custom export).
4. Jangan ubah fungsi lain yang sedia ada (jangan pecahkan laporan sedia ada).

## Titik kod utama
`app/main.py`
- `report_options()` (~baris 903) — senarai pilihan/penapis laporan
- carta bar flowable (~baris 1007)
- konfigurasi `"charts"` (~baris 1154)
- `api_export_pdf()` (~baris 1339), `api_export_pdf_custom()` (~baris 1360)
- `build_pdf()` (~baris 1404), `build_custom_pdf()` (~baris 1530)

`app/static/app.html`
- grid carta (`chart-grid`) + borang cetak "Laporan PDF"

## Cara uji
1. `python -m pip install -r requirements.txt` (jika perlu)
2. `python -m app.main` → http://127.0.0.1:5000
3. Log masuk: `admin` / `admin123`
4. Pilih beberapa carta → jana Laporan PDF → sahkan **hanya carta terpilih** muncul.
5. Uji penapis **"Lain-lain"** (taip nilai) → sahkan penapisan berfungsi.

## Piawaian projek
- Ikut gaya sedia ada (Flask + ReportLab + `app.html` vanilla JS).
- Simpan audit/amaran seperti biasa. Jangan cetak rahsia/kelayakan.
- Jalankan `python -m pytest tests` jika berkaitan.
