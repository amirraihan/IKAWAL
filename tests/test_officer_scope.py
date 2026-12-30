from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest

from app import main as main_app


class OfficerScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="officer_scope_")
        src_db = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ikawal.db"
        )
        self.test_db = os.path.join(self.tmpdir, "test_ikawal.db")
        shutil.copy2(src_db, self.test_db)
        self._prev_env_db = os.environ.get("IKAWAL_DB")
        self._prev_app_db = main_app.DB_PATH
        os.environ["IKAWAL_DB"] = self.test_db
        main_app.DB_PATH = self.test_db
        self.client = main_app.app.test_client()

    def tearDown(self):
        if self._prev_env_db is None:
            os.environ.pop("IKAWAL_DB", None)
        else:
            os.environ["IKAWAL_DB"] = self._prev_env_db
        main_app.DB_PATH = self._prev_app_db
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _rows(self, sql, params=()):
        con = sqlite3.connect(self.test_db)
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute(sql, params).fetchall()]
        finally:
            con.close()

    def _exec(self, sql, params=()):
        con = sqlite3.connect(self.test_db)
        try:
            con.execute(sql, params)
            con.commit()
        finally:
            con.close()

    def _login_user(self, username):
        rows = self._rows("SELECT * FROM users WHERE username=?", (username,))
        acc = rows[0]
        role = main_app.UI_TO_ROLE.get(acc["role"], "boss")
        with self.client.session_transaction() as sess:
            sess.clear()
            sess["role"] = role
            sess["name"] = acc["name"]
            sess["username"] = acc["username"]
            sess["user_id"] = acc["id"]
        return acc

    def test_general_modules_keep_full_data_for_pegawai(self):
        acc = self._login_user("piyusuf")
        total = self._rows("SELECT COUNT(*) AS n FROM records")[0]["n"]

        sync = self.client.get("/api/sync/records")
        self.assertEqual(sync.status_code, 200)
        payload = sync.get_json()
        self.assertEqual(payload["count"], total)
        self.assertGreater(
            len({r["pegawai"] for r in payload["records"]}), 1,
            "Dashboard/Senarai mesti terima semua pegawai",
        )

        data = self.client.get("/api/data").get_json()
        self.assertEqual(data["all_count"], total)
        self.assertGreater(len(data["officers"]), 1)

        opts = self.client.get("/api/options").get_json()
        self.assertGreater(len(opts["pegawai"]), 1)

        # Carian Senarai Tahanan tidak disekat kepada fail sendiri.
        other = self._rows(
            "SELECT * FROM records WHERE pegawai<>? LIMIT 1", (acc["name"],)
        )[0]
        found = self.client.get(
            "/api/data",
            query_string={"q": other["nama"], "filter": "semua"},
        ).get_json()["records"]
        self.assertTrue(any(r["id"] == other["id"] for r in found))

    def test_surat_pengesahan_endpoint_is_scoped_to_own_file(self):
        acc = self._login_user("piyusuf")
        own = self._rows("SELECT * FROM records WHERE pegawai=?", (acc["name"],))
        other = self._rows(
            "SELECT * FROM records WHERE pegawai<>? AND depot=? LIMIT 1",
            (acc["name"], "Papar"),
        )[0]

        res = self.client.get("/api/surat-pengesahan/records")
        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        self.assertEqual(payload["count"], len(own))
        self.assertEqual(len(payload["records"]), len(own))
        self.assertEqual({r["pegawai"] for r in payload["records"]}, {acc["name"]})
        self.assertFalse(
            any(r["id"] == other["id"] for r in payload["records"]),
            "Rekod pegawai lain tidak boleh masuk skop Surat ke Depot",
        )
        self.assertEqual(payload["officer"]["name"], acc["name"])
        self.assertTrue(payload["officer"]["restricted"])
        self.assertEqual(set(payload["officer"].keys()), {"restricted", "name"})

        me = self.client.get("/api/me").get_json()
        self.assertEqual(me["name"], acc["name"])
        self.assertNotIn("officer_id", me)
        self.assertNotIn("officer_name", me)

        # Admin dan Penyelia masih melihat semua rekod dalam Surat ke Depot.
        total = self._rows("SELECT COUNT(*) AS n FROM records")[0]["n"]
        self._login_user("admin")
        self.assertEqual(
            self.client.get("/api/surat-pengesahan/records").get_json()["count"], total
        )
        self._login_user("penyelia")
        self.assertEqual(
            self.client.get("/api/surat-pengesahan/records").get_json()["count"], total
        )

    def test_manual_account_without_same_name_records_keeps_full_dashboard_data(self):
        self._login_user("tbkaisyah")
        total = self._rows("SELECT COUNT(*) AS n FROM records")[0]["n"]

        # Tiada rekod dengan nama tepat akaun ini dalam data asal.
        dl = self.client.get("/api/surat-pengesahan/records").get_json()
        self.assertEqual(dl["count"], 0)
        self.assertEqual(dl["records"], [])
        self.assertTrue(dl["officer"]["restricted"])
        self.assertEqual(dl["officer"]["name"], "PI (TBK) NURUL AISYAH")

        # Keseluruhan (Dashboard/Senarai) mesti kekal berisi, bukan 0.
        sync = self.client.get("/api/sync/records").get_json()
        self.assertEqual(sync["count"], total)
        data = self.client.get("/api/data").get_json()
        self.assertEqual(data["all_count"], total)

    def test_account_with_matching_name_sees_only_own_file(self):
        acc = self._login_user("tbkaisyah")
        target = self._rows(
            "SELECT id FROM records WHERE depot='Papar' LIMIT 1"
        )[0]
        self._exec(
            "UPDATE records SET pegawai=? WHERE id=?",
            (acc["name"], target["id"]),
        )

        dl = self.client.get("/api/surat-pengesahan/records").get_json()
        self.assertEqual(dl["count"], 1)
        self.assertEqual([r["id"] for r in dl["records"]], [target["id"]])
        self.assertEqual(dl["records"][0]["pegawai"], acc["name"])

        total = self._rows("SELECT COUNT(*) AS n FROM records")[0]["n"]
        self.assertEqual(self.client.get("/api/sync/records").get_json()["count"], total)

        # Pegawai lain tidak melihat rekod tersebut.
        self._login_user("piyusuf")
        other_dl = self.client.get("/api/surat-pengesahan/records").get_json()
        self.assertFalse(any(r["id"] == target["id"] for r in other_dl["records"]))

    def test_matching_is_old_normalised_exact_name_only(self):
        acc = self._login_user("piyusuf")
        own_count = self.client.get("/api/surat-pengesahan/records").get_json()["count"]
        self.assertGreater(own_count, 0)
        sample = self._rows("SELECT id FROM records WHERE pegawai=? LIMIT 1", (acc["name"],))[0]

        # Ruang/huruf kecil masih sama selepas normalisasi (normText/clean_person_name).
        self._exec("UPDATE records SET pegawai=? WHERE id=?", ("  pi yusuf ", sample["id"]))
        self.assertEqual(
            self.client.get("/api/surat-pengesahan/records").get_json()["count"],
            own_count,
        )

        # Tiada padanan pangkat/fuzzy baru: format lain tidak lagi sepadan.
        self._exec("UPDATE records SET pegawai=? WHERE id=?", ("PI (TBK) PI YUSUF", sample["id"]))
        self.assertEqual(
            self.client.get("/api/surat-pengesahan/records").get_json()["count"],
            own_count - 1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
