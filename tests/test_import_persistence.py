from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest

from app import main as main_app


def _row(**overrides):
    row = {
        "tarikhMasuk": "01.12.2026",
        "tarikhTamat": "14.12.2026",
        "nama": "ALI BIN ABU",
        "jantina": "L",
        "umur": "30",
        "bangsa": "MELAYU",
        "warganegara": "MALAYSIA",
        "noReman": "26(9001)BD",
        "dokumen": "DOK",
        "pegawai": "PI YUSUF",
        "nomborFail": "(9001)2026",
        "depot": "PAPAR",
        "tindakan": "USIR",
        "kesalahan": "SEK 15",
        "catatan": "",
        "suratRayuan": "",
    }
    row.update(overrides)
    return row


class ImportPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="import_persistence_")
        self.test_db = os.path.join(self.tmpdir, "test_ikawal.db")
        self.backup_dir = os.path.join(self.tmpdir, "backups")
        self._prev_env_db = os.environ.get("IKAWAL_DB")
        self._prev_env_backup = os.environ.get("IKAWAL_BACKUP_DIR")
        self._prev_app_db = main_app.DB_PATH
        os.environ["IKAWAL_DB"] = self.test_db
        os.environ["IKAWAL_BACKUP_DIR"] = self.backup_dir
        main_app.DB_PATH = self.test_db
        main_app.init_db()
        self.client = main_app.app.test_client()

    def tearDown(self):
        if self._prev_env_db is None:
            os.environ.pop("IKAWAL_DB", None)
        else:
            os.environ["IKAWAL_DB"] = self._prev_env_db
        if self._prev_env_backup is None:
            os.environ.pop("IKAWAL_BACKUP_DIR", None)
        else:
            os.environ["IKAWAL_BACKUP_DIR"] = self._prev_env_backup
        main_app.DB_PATH = self._prev_app_db
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _login(self, client=None, role="staff", name="ADMIN BPK", username="admin"):
        client = client or self.client
        with client.session_transaction() as sess:
            sess.clear()
            sess["role"] = role
            sess["name"] = name
            sess["username"] = username
            sess["user_id"] = "test-" + username

    def _db_rows(self, sql, params=()):
        con = sqlite3.connect(self.test_db)
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute(sql, params).fetchall()]
        finally:
            con.close()

    def _count(self):
        return self._db_rows("SELECT COUNT(*) AS n FROM records")[0]["n"]

    def _import(self, rows, mode="replace", dup_mode="skip", filename="test.xlsx"):
        return self.client.post(
            "/api/import",
            json={
                "mode": mode,
                "dupMode": dup_mode,
                "filename": filename,
                "rows": rows,
            },
        )

    def _two_people(self):
        return [
            _row(),
            _row(
                nama="SITI BINTI ALI",
                jantina="P",
                umur="28 THN",
                noReman="26(9001)BD",
                nomborFail="(9002)2026",
                depot="KOTA KINABALU",
                tindakan="BEBAS",
                pegawai="PI (TBK) NURUL AISYAH",
            ),
        ]

    def test_replace_upload_persists_and_normalizes_rows(self):
        self._login()
        rows = self._two_people()
        # Third row is the same person/file as row 1 and must be skipped.
        rows.append(_row(nama="  ali bin abu ", jantina="L", umur="30"))

        res = self._import(rows, mode="replace")
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        body = res.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["saved"], 2)
        self.assertEqual(body["count"], 2)
        self.assertEqual(body["skipped"], 1)
        self.assertEqual(body["mode"], "replace")
        self.assertTrue(body["warnings"])
        self.assertEqual(self._count(), 2)

        persisted = self._db_rows("SELECT * FROM records ORDER BY nama")
        self.assertEqual(len(persisted), 2)
        ali = next(r for r in persisted if r["nama"] == "ALI BIN ABU")
        siti = next(r for r in persisted if r["nama"] == "SITI BINTI ALI")
        self.assertEqual(ali["jantina"], "Lelaki")
        self.assertEqual(ali["umur"], 30)
        self.assertEqual(ali["tarikh_masuk"], "2026-12-01")
        self.assertEqual(ali["tarikh_tamat_reman"], "2026-12-14")
        self.assertEqual(ali["depot"], "Papar")
        self.assertEqual(ali["tindakan"], "Usir")
        self.assertEqual(ali["jenis_kesalahan"], "SEK 15")
        self.assertEqual(ali["surat_rayuan"], "Tiada")
        self.assertEqual(siti["jantina"], "Perempuan")
        self.assertEqual(siti["umur"], 28)
        self.assertEqual(siti["depot"], "Kota Kinabalu")
        self.assertEqual(siti["tindakan"], "Bebas")
        self.assertEqual(siti["pegawai"], "PI (TBK) NURUL AISYAH")

        # Fresh session/client reads the records from SQLite, not localStorage.
        fresh = main_app.app.test_client()
        self._login(fresh)
        sync = fresh.get("/api/sync/records").get_json()
        self.assertEqual(sync["count"], 2)
        names = {r["nama"] for r in sync["records"]}
        self.assertEqual(names, {"ALI BIN ABU", "SITI BINTI ALI"})

        data = fresh.get("/api/data").get_json()
        self.assertEqual(data["all_count"], 2)
        self.assertEqual(data["stats"]["total_all"], 2)
        officer_names = {o["name"] for o in data["officers"]}
        self.assertIn("PI YUSUF", officer_names)
        self.assertIn("PI (TBK) NURUL AISYAH", officer_names)

        # Officer scope for Surat Pengesahan uses exact normalised name.
        self._login(fresh, role="boss", name="PI YUSUF", username="piyusuf")
        self.assertEqual(fresh.get("/api/sync/records").get_json()["count"], 2)
        surat = fresh.get("/api/surat-pengesahan/records").get_json()
        self.assertEqual(surat["count"], 1)
        self.assertEqual(surat["records"][0]["nama"], "ALI BIN ABU")

        self._login(
            fresh,
            role="boss",
            name="PI (TBK) NURUL AISYAH",
            username="tbkaisyah",
        )
        surat = fresh.get("/api/surat-pengesahan/records").get_json()
        self.assertEqual(surat["count"], 1)
        self.assertEqual(surat["records"][0]["nama"], "SITI BINTI ALI")

        audits = self._db_rows(
            "SELECT * FROM audit WHERE action = ? ORDER BY id DESC", ("Muat naik fail",)
        )
        self.assertTrue(audits)
        self.assertIn("2 rekod disimpan", audits[0]["detail"])

    def test_append_skips_duplicates_reports_warning_and_can_replace(self):
        self._login()
        self.assertEqual(self._import(self._two_people()).status_code, 200)

        incoming = [
            _row(),  # already in DB -> skipped
            _row(
                nama="BUDI BIN SULAIMAN",
                noReman="26(9003)BD",
                nomborFail="(9003)2026",
                pegawai="PI YUSUF",
            ),
            _row(
                nama="BUDI BIN SULAIMAN",
                noReman="26(9003)BD",
                nomborFail="(9003)2026",
                pegawai="PI YUSUF",
            ),  # duplicate within uploaded file -> skipped
        ]
        res = self._import(incoming, mode="append")
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        body = res.get_json()
        self.assertEqual(body["added"], 1)
        self.assertEqual(body["skipped"], 2)
        self.assertEqual(body["count"], 3)
        self.assertTrue(any("duplikat" in w.lower() for w in body["warnings"]))
        self.assertEqual(self._count(), 3)

        # Re-uploading the same file in append mode must not create duplicates.
        res = self._import(incoming, mode="append")
        body = res.get_json()
        self.assertEqual(body["added"], 0)
        self.assertEqual(body["skipped"], 3)
        self.assertEqual(body["count"], 3)
        self.assertEqual(self._count(), 3)

        # Append with replace updates the matching row in place.
        updated = _row(pegawai="PI (TBK) NURUL AISYAH", tindakan="BEBAS")
        res = self._import([updated], mode="append", dup_mode="replace")
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True))
        body = res.get_json()
        self.assertEqual(body["added"], 0)
        self.assertEqual(body["replaced"], 1)
        self.assertEqual(body["count"], 3)
        rows = self._db_rows(
            "SELECT pegawai, tindakan FROM records WHERE nama = ?", ("ALI BIN ABU",)
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pegawai"], "PI (TBK) NURUL AISYAH")
        self.assertEqual(rows[0]["tindakan"], "Bebas")

    def test_failed_import_rolls_back_and_keeps_existing_records(self):
        self._login()
        self.assertEqual(self._import(self._two_people()).status_code, 200)
        before = self._db_rows("SELECT id, nama FROM records ORDER BY id")

        original_insert = main_app._insert_record
        calls = {"n": 0}

        def failing_insert(db, rec):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("simulated disk write failure")
            return original_insert(db, rec)

        main_app._insert_record = failing_insert
        try:
            res = self._import(
                [
                    _row(nama="BARU SATU", noReman="26(9101)BD"),
                    _row(nama="BARU DUA", noReman="26(9102)BD"),
                ],
                mode="replace",
            )
        finally:
            main_app._insert_record = original_insert

        self.assertEqual(res.status_code, 500)
        body = res.get_json()
        self.assertIn("Gagal menyimpan", body["error"])
        # The DELETE from replace must also have rolled back.
        after = self._db_rows("SELECT id, nama FROM records ORDER BY id")
        self.assertEqual(after, before)
        self.assertEqual(self._count(), 2)

    def test_non_admin_cannot_import_and_invalid_payload_preserves_data(self):
        self._login()
        self.assertEqual(self._import(self._two_people()).status_code, 200)

        self._login(role="boss", name="PI YUSUF", username="piyusuf")
        denied = self._import([_row(nama="TIDAK DIBENARKAN")], mode="replace")
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self._count(), 2)

        self._login()
        empty = self.client.post(
            "/api/import",
            json={"mode": "replace", "filename": "empty.xlsx", "rows": []},
        )
        self.assertEqual(empty.status_code, 400)

        invalid = self._import(
            [{"nama": "", "nomborFail": ""}, {"catatan": "tiada nama"}],
            mode="replace",
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self._count(), 2)

    def test_import_survives_new_connection_and_creates_backup(self):
        self._login()
        res = self._import(self._two_people())
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["backup_path"])
        self.assertTrue(os.path.exists(body["backup_path"]))

        # The backup is a usable SQLite snapshot containing the saved rows.
        backup_con = sqlite3.connect(body["backup_path"])
        try:
            self.assertEqual(
                backup_con.execute("SELECT COUNT(*) FROM records").fetchone()[0], 2
            )
        finally:
            backup_con.close()
        self.assertTrue(
            any(name.startswith("auto_replace_") for name in os.listdir(self.backup_dir))
        )

        # A brand-new connection sees committed data, proving durability.
        con = sqlite3.connect(self.test_db)
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM records").fetchone()[0], 2)
        finally:
            con.close()

        # Simulate an app restart with a brand-new client and login.
        restarted = main_app.app.test_client()
        self._login(restarted)
        self.assertEqual(restarted.get("/api/sync/records").get_json()["count"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
