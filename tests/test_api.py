import json, pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.main import app

ROOT = pathlib.Path(__file__).resolve().parents[1]
load = lambda p: json.loads((ROOT / p).read_text("utf-8"))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.c = app.test_client()

    def post_import(self, raw):
        return self.c.post("/api/import", data=raw, content_type="application/json")

    def test_full_demo_scenario(self):
        demo = (ROOT / "data/demo.json").read_bytes()
        self.assertEqual(self.post_import(demo).status_code, 200)
        self.assertEqual(self.c.get("/api/export").get_json(), load("tests/expected/expected_before_cancel.json"))
        self.assertEqual(self.c.post("/api/requests/R101/cancel").status_code, 200)
        self.assertEqual(self.c.get("/api/export").get_json(), load("tests/expected/expected_after_cancel_R101.json"))

    def test_import_saved_results_in_either_key_order(self):
        for name in ("expected_before_cancel.json", "expected_after_cancel_R101.json"):
            result = load("tests/expected/" + name)
            for payload in (result, dict(reversed(result.items()))):
                response = self.c.post("/api/import", json=payload)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.get_json()["read_only"])
                self.assertEqual(self.c.get("/api/state").get_json()["requests"], result["requests"])
                self.assertEqual(self.c.get("/api/export").get_json(), result)

    def test_result_rejects_mutations_and_survives_invalid_import(self):
        result = load("tests/expected/expected_before_cancel.json")
        self.c.post("/api/import", json=result)
        for url in ("/api/requests/R101/cancel", "/api/undo", "/api/warehouses"):
            self.assertEqual(self.c.post(url).status_code, 409)
        for invalid in ({"free_stock": {"ONT": -1}}, {"requests": [{"id": "A", "status": "other", "shortages": {}}]}):
            self.assertEqual(self.c.post("/api/import", json=result | invalid).status_code, 400)
        self.assertEqual(self.c.get("/api/export").get_json(), result)
        self.assertEqual(self.c.post("/api/demo").status_code, 200)
        self.assertEqual(self.c.post("/api/requests/R101/cancel").status_code, 200)

    def test_bad_import_keeps_previous_set(self):
        self.post_import((ROOT / "data/demo.json").read_bytes())
        for bad in (b"{not json", b"", '{"stock":{"A":-1},"requests":[]}'.encode()):
            r = self.post_import(bad)
            self.assertEqual(r.status_code, 400)
            self.assertTrue(r.get_json()["error"])
        st = self.c.get("/api/state").get_json()
        self.assertTrue(st["loaded"])
        self.assertEqual(len(st["requests"]), 4)

    def test_multipart_upload_and_bom(self):
        import io
        raw = b"\xef\xbb\xbf" + (ROOT / "data/demo.json").read_bytes()
        r = self.c.post("/api/import", data={"file": (io.BytesIO(raw), "demo.json")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200)

    def test_non_utf8_rejected(self):
        self.assertEqual(self.post_import("{}".encode("utf-16")).status_code, 400)

    def test_cancel_unknown_and_waiting(self):
        self.post_import((ROOT / "data/demo.json").read_bytes())
        self.assertEqual(self.c.post("/api/requests/XXX/cancel").status_code, 404)
        self.assertEqual(self.c.post("/api/requests/R102/cancel").status_code, 409)

    def test_static_served(self):
        for p in ("/", "/app.js", "/style.css"):
            self.assertEqual(self.c.get(p).status_code, 200)


if __name__ == "__main__":
    unittest.main()
