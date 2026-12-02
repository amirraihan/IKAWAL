# web/src/ — Sumber binaan (build sources)

Folder ini mengandungi **sumber** untuk menjana fail HTML berdiri sendiri.
Fail HTML itu adalah hasil (output) — edit templat di sini dan bina semula.

- `app.html` (hub IKAWAL) dijana ke `app/static/app.html` — inilah UI yang
  disajikan oleh aplikasi Flask pada `/app`.
- `sistem_tahanan.html`, `reman35_contoh.html` dijana ke `web/dist/`.

## Kandungan

| Fail | Guna |
|------|------|
| `app.template.html` | Templat app IRINGKAWAL BPK 2026 (token `/*__SHEETJS__*/`, `/*__DEFAULT_DATA__*/[]`, `__DEVIN_AVATAR__`) |
| `sistem.template.html` | Templat Sistem Pengurusan Data Tahanan + Reman 35 (token `/*__SHEETJS__*/`, `__SEED__`, `__DEVIN_AVATAR__`) |
| `sheetjs.min.js` | Pustaka SheetJS (import/eksport Excel), dibenam ke dalam HTML |
| `data.json` | Data IRINGKAWAL (2115 baris, 15 kolum) untuk `app.html` |
| `seed.json` | Data sistem tahanan (2115 rekod) untuk `sistem_tahanan.html` |
| `devin_b64.txt` | Avatar Devin (data URI JPEG base64) |
| `build_app.py` | Bina `app/static/app.html` |
| `build_sistem.py` | Bina `web/dist/sistem_tahanan.html` |
| `make_sample.py` | Bina `web/dist/reman35_contoh.html` (contoh borang) |

## Cara bina

Dari akar repo:

```bash
python web/src/build_app.py       # -> app/static/app.html
python web/src/build_sistem.py    # -> web/dist/sistem_tahanan.html
python web/src/make_sample.py     # -> web/dist/reman35_contoh.html  (selepas build_sistem)
```

Setiap output ialah satu fail HTML yang berdiri sendiri (data + SheetJS + avatar
di-embed), boleh dibuka terus dalam pelayar tanpa pelayan.
