import unittest

from app.engine import Session
from app.main import app


def request(rid, priority, **items):
    return {"id": rid, "priority": priority, "items": items}


class FulfilmentTests(unittest.TestCase):
    def test_demo_search_preview_and_confirm(self):
        client = app.test_client()
        before = client.post("/api/demo").get_json()
        url = "/api/requests/R102/fulfilment-options"
        self.assertEqual(client.get(url).get_json()["options"], [
            {"request": "R101", "priority": 2, "released": {"CORD": 2, "ONT": 3}}])
        self.assertEqual(client.get("/api/state").get_json(), before)
        self.assertEqual(client.get("/api/requests/R101/fulfilment-options").status_code, 409)
        self.assertEqual(client.get("/api/requests/missing/fulfilment-options").status_code, 404)
        self.assertEqual(client.post("/api/requests/R103/cancel?for_request=R102").status_code, 409)
        self.assertEqual(client.get("/api/state").get_json(), before)
        self.assertEqual(client.post("/api/requests/R101/cancel?for_request=R102").status_code, 200)
        states = {r["id"]: r["status"] for r in client.get("/api/export").get_json()["requests"]}
        self.assertEqual(states["R102"], "reserved")

    def test_earlier_waiting_request_gets_the_release_first(self):
        s = Session.load({"stock": {"A": 1}, "requests": [
            request("R1", 1, A=1), request("R10", 2, A=1), request("R2", 2, A=1)]})
        self.assertEqual(s.fulfilment_options("R10"), [])
        self.assertEqual([o["request"] for o in s.fulfilment_options("R2")], ["R1"])

    def test_two_partial_cancellations_do_not_count_as_one(self):
        s = Session.load({"stock": {"A": 1, "B": 1}, "requests": [
            request("R1", 1, A=1), request("R2", 1, B=1), request("R3", 2, A=1, B=1)]})
        self.assertEqual(s.fulfilment_options("R3"), [])

    def test_routes_and_alternative_donors_match_real_cancellations(self):
        data = {"stock": {"A": 3}, "requests": [
            request("R1", 1, A=1), request("R2", 2, A=1), request("R3", 3, A=1), request("R4", 4, A=1)]}
        config = {"warehouses": {k: {"A": 1} for k in ("N", "S", "X")}, "default_warehouse": "N",
                  "destinations": {"R2": "S", "R3": "X"}, "routes": [{"from": "S", "to": "N", "minutes": 10}]}
        s = Session.load(data).reconfigured(config)
        self.assertEqual([o["request"] for o in s.fulfilment_options("R4")], ["R2", "R1"])
        for rid in ("R1", "R2", "R3"):
            self.assertEqual("R4" in s.preview_cancel(rid)["newly_reserved"], rid in ("R1", "R2"))
