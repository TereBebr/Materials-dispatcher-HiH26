import json, pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.engine import Session, ActionError
from app.main import app

ROOT = pathlib.Path(__file__).resolve().parents[1]
demo = json.loads((ROOT / "data/demo.json").read_text("utf-8"))
before = json.loads((ROOT / "tests/expected/expected_before_cancel.json").read_text("utf-8"))
after = json.loads((ROOT / "tests/expected/expected_after_cancel_R101.json").read_text("utf-8"))


class FeatureTests(unittest.TestCase):
    def test_undo_restores_exact_state(self):
        s = Session.load(demo)
        s.cancel("R101")
        self.assertEqual(s.snapshot(), after)
        s.undo()
        self.assertEqual(s.snapshot(), before)
        self.assertFalse(s.details()["can_undo"])

    def test_undo_only_last_cancel(self):
        s = Session.load(demo)
        s.cancel("R101"); s.cancel("R103")
        s.undo()
        st = {r["id"]: r["status"] for r in s.snapshot()["requests"]}
        self.assertEqual(st["R103"], "reserved")
        self.assertEqual(st["R101"], "cancelled")
        self.assertEqual(s.details()["undo_target"], "R101")

    def test_undo_without_cancels(self):
        with self.assertRaises(ActionError) as e:
            Session.load(demo).undo()
        self.assertEqual(e.exception.code, 409)

    def test_preview_does_not_change_state(self):
        s = Session.load(demo)
        p = s.preview_cancel("R101")
        self.assertEqual(s.snapshot(), before)
        self.assertEqual(p["newly_reserved"], ["R102"])
        self.assertEqual(p["released"], {"CORD": 2, "ONT": 3})
        self.assertEqual(p["free_before"], {"CORD": 2, "ONT": 2, "ADAPTER": 1})
        self.assertEqual(p["free_after"], {"CORD": 0, "ONT": 1, "ADAPTER": 0})
        self.assertEqual(p["still_waiting"], [])

    def test_preview_matches_real_cancel(self):
        s = Session.load(demo)
        p = s.preview_cancel("R101")
        s.cancel("R101")
        self.assertEqual(p["free_after"], s.snapshot()["free_stock"])

    def test_preview_errors(self):
        s = Session.load(demo)
        with self.assertRaises(ActionError): s.preview_cancel("R102")
        with self.assertRaises(ActionError): s.preview_cancel("NOPE")

    def test_waiting_reasons(self):
        d = Session.load(demo).details()
        r102 = next(r for r in d["requests"] if r["id"] == "R102")
        by = {x["material"]: x for x in r102["reasons"]}
        self.assertEqual(by["CORD"]["need"], 4)
        self.assertEqual(by["CORD"]["free"], 2)
        self.assertEqual(by["CORD"]["lack"], 2)
        self.assertEqual({h["id"]: h["qty"] for h in by["CORD"]["holders"]}, {"R103": 2, "R101": 2})
        self.assertEqual(by["ONT"]["lack"], 2)
        self.assertTrue(all(r["reasons"] == [] for r in d["requests"] if r["status"] != "waiting"))

    def test_history_and_last_change(self):
        s = Session.load(demo)
        self.assertEqual([h["type"] for h in s.history], ["import"])
        self.assertIsNone(s.details()["last_change"])
        s.cancel("R101")
        lc = s.details()["last_change"]
        self.assertEqual(lc["type"], "cancel")
        self.assertEqual({c["id"]: (c["from"], c["to"]) for c in lc["changes"]},
                         {"R101": ("reserved", "cancelled"), "R102": ("waiting", "reserved")})
        s.undo()
        self.assertEqual([h["type"] for h in s.history], ["import", "cancel", "undo"])

    def test_export_has_no_extra_fields(self):
        s = Session.load(demo)
        s.cancel("R101"); s.undo()
        self.assertEqual(set(s.snapshot()), {"requests", "free_stock"})
        self.assertEqual(set(s.snapshot()["requests"][0]), {"id", "status", "shortages"})

    def test_scheduled_date_is_display_only(self):
        d = json.loads(json.dumps(demo))
        for i, r in enumerate(d["requests"]): r["scheduledDate"] = f"2026-12-0{i + 1}"
        s = Session.load(d)
        self.assertEqual(s.snapshot(), before)
        self.assertEqual(next(r for r in s.details()["requests"] if r["id"] == "R104")["scheduledDate"], "2026-12-01")


class ApiFeatureTests(unittest.TestCase):
    def setUp(self):
        self.c = app.test_client()
        self.c.post("/api/demo")

    def test_preview_undo_flow(self):
        p = self.c.get("/api/requests/R101/preview-cancel")
        self.assertEqual(p.status_code, 200)
        self.assertEqual(self.c.get("/api/export").get_json(), before)  # предпросмотр ничего не меняет
        self.c.post("/api/requests/R101/cancel")
        self.assertEqual(self.c.get("/api/export").get_json(), after)
        r = self.c.post("/api/undo")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get("/api/export").get_json(), before)
        self.assertEqual(self.c.post("/api/undo").status_code, 409)

    def test_preview_errors(self):
        self.assertEqual(self.c.get("/api/requests/R102/preview-cancel").status_code, 409)
        self.assertEqual(self.c.get("/api/requests/ZZZ/preview-cancel").status_code, 404)

    def test_reset_and_demo_file(self):
        r = self.c.get("/api/demo-file")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(json.loads(r.data.decode("utf-8")), demo)
        self.assertEqual(self.c.post("/api/reset").get_json(), {"loaded": False})
        self.assertEqual(self.c.get("/api/state").get_json(), {"loaded": False})
        self.assertEqual(self.c.get("/api/export").status_code, 409)
        self.assertEqual(self.c.post("/api/undo").status_code, 409)

    def test_failed_import_keeps_history(self):
        self.c.post("/api/requests/R101/cancel")
        self.assertEqual(self.c.post("/api/import", data=b"{bad", content_type="application/json").status_code, 400)
        st = self.c.get("/api/state").get_json()
        self.assertEqual(len(st["history"]), 2)
        self.assertTrue(st["can_undo"])


if __name__ == "__main__":
    unittest.main()
