import json, pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.engine import Session, ValidationError, ActionError

ROOT = pathlib.Path(__file__).resolve().parents[1]
load = lambda p: json.loads((ROOT / p).read_text("utf-8"))
demo = load("data/demo.json")
before = load("tests/expected/expected_before_cancel.json")
after = load("tests/expected/expected_after_cancel_R101.json")


def statuses(snap):
    return {r["id"]: r["status"] for r in snap["requests"]}


class EngineTests(unittest.TestCase):
    def test_before_cancel_matches_expected(self):
        self.assertEqual(Session.load(demo).snapshot(), before)

    def test_after_cancel_matches_expected(self):
        s = Session.load(demo)
        s.cancel("R101")
        self.assertEqual(s.snapshot(), after)

    def test_deterministic(self):
        self.assertEqual(Session.load(demo).snapshot(), Session.load(demo).snapshot())

    def test_no_partial_reservation(self):
        self.assertEqual(Session.load(demo).free, {"CORD": 2, "ONT": 2, "ADAPTER": 1})

    def test_priority_then_number(self):
        d = {"stock": {"A": 1}, "requests": [
            {"id": "R2", "priority": 1, "items": {"A": 1}},
            {"id": "R1", "priority": 1, "items": {"A": 1}},
            {"id": "R0", "priority": 2, "items": {"A": 1}}]}
        self.assertEqual(statuses(Session.load(d).snapshot()),
                         {"R0": "waiting", "R1": "reserved", "R2": "waiting"})

    def test_natural_order(self):
        d = {"stock": {"A": 1}, "requests": [
            {"id": "R10", "priority": 1, "items": {"A": 1}},
            {"id": "R2", "priority": 1, "items": {"A": 1}}]}
        st = statuses(Session.load(d).snapshot())
        self.assertEqual((st["R2"], st["R10"]), ("reserved", "waiting"))

    def test_cancel_errors(self):
        s = Session.load(demo)
        with self.assertRaises(ActionError) as e:
            s.cancel("NOPE")
        self.assertEqual(e.exception.code, 404)
        with self.assertRaises(ActionError):
            s.cancel("R102")  # waiting
        s.cancel("R101")
        with self.assertRaises(ActionError):
            s.cancel("R101")  # уже отменена

    def test_chain_cancel_keeps_invariants(self):
        s = Session.load(demo)
        s.cancel("R101"); s.cancel("R103")
        snap = s.snapshot()
        self.assertEqual(statuses(snap)["R101"], "cancelled")
        self.assertTrue(all(v >= 0 for v in snap["free_stock"].values()))

    def test_validation_rejects(self):
        bad_cases = [
            [], {"stock": {}}, {"requests": []},
            {"stock": {"A": -1}, "requests": []},
            {"stock": {"A": 1.5}, "requests": []},
            {"stock": {"A": 1}, "requests": [{"id": "R1", "priority": 1, "items": {"B": 1}}]},
            {"stock": {"A": 1}, "requests": [{"id": "R1", "priority": 1, "items": {"A": 0}}]},
            {"stock": {"A": 1}, "requests": [{"id": "R1", "priority": 1, "items": {"A": 1}},
                                              {"id": "R1", "priority": 1, "items": {"A": 1}}]},
            {"stock": {"A": 1}, "requests": [{"id": "R1", "priority": "x", "items": {"A": 1}}]},
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                Session.load(bad)

    def test_limits(self):
        d = {"stock": {"A": 1}, "requests": [{"id": f"R{i}", "priority": 1, "items": {"A": 1}} for i in range(501)]}
        with self.assertRaises(ValidationError):
            Session.load(d)


if __name__ == "__main__":
    unittest.main()
