import json
import pathlib
import unittest
from copy import deepcopy

from app.engine import Session
from app.main import app


ROOT = pathlib.Path(__file__).resolve().parents[1]


def fixture(name):
    return json.loads((ROOT / "data" / name).read_text("utf-8"))


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture("demo.json")
        self.config = fixture("warehouses.demo.json")
        self.session = Session.load(self.data).reconfigured(self.config)

    def test_preview_cancel_and_undo_restore_sources(self):
        s = self.session
        before = deepcopy(s.inventory.free)
        supplies = deepcopy(s.inventory.reservations)
        preview = s.preview_cancel("R101")
        self.assertEqual(preview["newly_reserved"], ["R102"])
        self.assertEqual(s.inventory.free, before)
        self.assertEqual(preview["released_by_warehouse"], [
            {"from": "Север", "to": "Север", "minutes": 0, "items": {"ONT": 1}},
            {"from": "Юг", "to": "Север", "minutes": 30, "items": {"CORD": 2, "ONT": 2}},
        ])
        s.cancel("R101")
        self.assertEqual(s.inventory.reservations["R103"], supplies["R103"])
        self.assertEqual(s.inventory.reservations["R104"], supplies["R104"])
        self.assertEqual(s.inventory.reservations["R102"]["Север"], {"ONT": 1})
        self.assertEqual(s.inventory.free["Юг"], {"CORD": 0, "ONT": 1, "ADAPTER": 0})
        s.undo()
        self.assertEqual(s.inventory.free, before)
        self.assertEqual(s.inventory.reservations, supplies)

    def test_only_direct_inbound_routes_and_atomic_reservation(self):
        data = {"stock": {"A": 5, "B": 1}, "requests": [
            {"id": "R1", "priority": 1, "items": {"A": 5, "B": 1}},
            {"id": "R2", "priority": 2, "items": {"A": 5}},
        ]}
        config = {"warehouses": {"N": {"A": 1}, "S": {"A": 4}, "X": {"B": 1}},
                  "default_warehouse": "N", "routes": [
                      {"from": "S", "to": "N", "minutes": 10},
                      {"from": "N", "to": "X", "minutes": 3},
                      {"from": "X", "to": "S", "minutes": 2}]}
        s = Session.load(data).reconfigured(config)
        self.assertEqual(s.shortages["R1"], {"B": 1})
        self.assertEqual(s.details()["requests"][0]["reasons"][0]["reachable_stock"], 0)
        self.assertEqual(s.inventory.reservations, {"R2": {"N": {"A": 1}, "S": {"A": 4}}})
        self.assertEqual(s.free, {"A": 0, "B": 1})

    def test_local_then_fastest_then_name(self):
        data = {"stock": {"A": 8}, "requests": [{"id": "1", "priority": 1, "items": {"A": 5}}]}
        config = {"warehouses": {k: {"A": 2} for k in ("Local", "B", "A", "Fast")},
                  "default_warehouse": "Local", "routes": [
                      {"from": k, "to": "Local", "minutes": t} for k, t in (("B", 50), ("A", 50), ("Fast", 1))]}
        s = Session.load(data).reconfigured(config)
        self.assertEqual(s.inventory.reservations["1"], {"Local": {"A": 2}, "Fast": {"A": 2}, "A": {"A": 1}})

    def test_reconfigure_preserves_cancellations(self):
        self.session.cancel("R101")
        self.config["routes"] = []
        s = self.session.reconfigured(self.config)
        self.assertEqual(s.status["R101"], "cancelled")
        s.undo()
        self.assertEqual(s.status["R101"], "waiting")
        self.assertEqual(s.snapshot(), Session.load(self.data).reconfigured(self.config).snapshot())

    def test_validate_and_failed_apply_leave_session_untouched(self):
        client = app.test_client()
        client.post("/api/import", json=self.data)
        before = client.get("/api/state").get_json()
        self.assertEqual(client.post("/api/warehouses/validate", json=self.config).status_code, 200)
        for change in ({"warehouses": {"Север": {"ONT": 10}}}, {"destinations": {"R101": "Q"}},
                       {"routes": self.config["routes"] * 2}, {"default_warehouse": []},
                       {"routes": [{"from": "Север", "to": "Юг", "minutes": True}]}):
            with self.subTest(change=change):
                self.assertEqual(client.post("/api/warehouses", json=self.config | change).status_code, 400)
                self.assertEqual(client.get("/api/state").get_json(), before)
        self.assertEqual(client.post("/api/warehouses", json=self.config).status_code, 200)
        self.assertEqual(client.get("/api/export").get_json(), self.session.snapshot())
        self.assertEqual(client.post("/api/import", json=self.data).get_json()["warehouse_config"]["routes"], [])
