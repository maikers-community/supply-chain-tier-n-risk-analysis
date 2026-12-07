"""Robustness of /analyze and /simulate: odd input never crashes and gets a clear answer.
Offline: no OpenAI key, no Neo4j, weather/prices modules hidden (their own tests are in test_extras.py / test_ai.py)."""
import csv
import json
import math
import os
import re
import sys
import unittest
from unittest import mock

os.environ.pop("OPENAI_API_KEY", None)
os.environ.pop("NEO4J_URI", None)

from backend import api  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "data", "suppliers.csv")) as f:
    SUPPLIERS = list(csv.DictReader(f))
OFFLINE = {"backend.weather": None, "backend.prices": None}  # None in sys.modules = ImportError -> []


def analyze(**body) -> dict:
    """Endpoint function + strict JSON round trip (NaN/inf would fail here, as they would in a browser)."""
    with mock.patch.dict(sys.modules, OFFLINE):
        return json.loads(json.dumps(api.analyze_endpoint(api.AnalyzeReq(**body)), allow_nan=False))


def status(call) -> tuple[int, str]:
    try:
        call()
    except api.HTTPException as e:
        return e.status_code, e.detail
    return 200, ""


class NotRelevant(unittest.TestCase):
    def assert_not_relevant(self, r):
        ev = r["event"]
        self.assertFalse(ev["relevant"])
        self.assertIsNone(ev["company_id"])
        self.assertEqual(ev["weeks"], 0.0)
        self.assertTrue(ev["rationale"])  # says why, e.g. "no supplier from our network is named"
        for k in ("graph", "sim_no_mitigation", "sim_mitigated", "scenario_table", "sensitivity", "recommendation"):
            self.assertIsNone(r[k], k)
        for k in ("alternatives", "emails", "weather", "prices"):
            self.assertEqual(r[k], [], k)

    def test_custom_text_without_known_supplier(self):
        for text in ("Local bakery wins award for best croissant",
                     "Fire at an unknown refinery in Texas shuts production for six weeks",
                     "x" * 50_000):
            with self.subTest(text=text[:40]):
                self.assert_not_relevant(analyze(text=text))

    def test_weeks_override_does_not_make_irrelevant_news_relevant(self):
        self.assert_not_relevant(analyze(text="Quarterly results beat forecasts", weeks=8))


class BadInput(unittest.TestCase):
    def test_empty_or_blank_text_is_422(self):
        for body in ({"text": ""}, {"text": "   \n\t"}, {}, {"news_id": ""}):
            with self.subTest(body=body):
                code, detail = status(lambda: api.analyze_endpoint(api.AnalyzeReq(**body)))
                self.assertEqual(code, 422)
                self.assertIn("news_id", detail)

    def test_blank_text_falls_back_to_news_id(self):
        self.assertEqual(analyze(news_id="N1", text="  ")["event"]["company_id"], "S11")

    def test_weeks_out_of_range_is_422(self):
        for w in (0, -2, 52.5, 1000, math.nan, math.inf):
            with self.subTest(weeks=w):
                for call in (lambda: api.analyze_endpoint(api.AnalyzeReq(news_id="N1", weeks=w)),
                             lambda: api.simulate_endpoint(api.SimulateReq(supplier_id="S11", weeks=w))):
                    code, detail = status(call)
                    self.assertEqual(code, 422)
                    self.assertIn("weeks", detail)

    def test_edge_of_range_is_ok(self):
        self.assertEqual(analyze(news_id="N1", weeks=52)["sim_no_mitigation"]["weeks"], 52)
        self.assertEqual(analyze(news_id="N1", weeks=0.5)["sim_no_mitigation"]["weeks"], 0.5)


class Signals(unittest.TestCase):
    """GET /signals: weather at every site and World Bank prices without any news event."""

    def test_offline_and_without_modules_both_parts_are_empty(self):
        with mock.patch.dict(sys.modules, OFFLINE):
            self.assertEqual(api.signals_endpoint(), {"weather": [], "market": []})

    def test_every_site_checked_and_linked_to_products(self):
        from types import SimpleNamespace
        storm = SimpleNamespace(site_alerts=lambda lat, lon: [{"alert": "Strong wind: 90 km/h gusts on 2026-12-09",
                                                               "value": 90.0, "date": "2026-12-09", "source": "open-meteo"}])
        with mock.patch.dict(sys.modules, {"backend.weather": storm}):
            r = json.loads(json.dumps(api.signals_endpoint(), allow_nan=False))
        by_site = {w["site_id"]: w for w in r["weather"]}
        self.assertEqual(set(by_site), set(api.SUPPLIERS) | set(api.PLANTS))  # every supplier and plant site
        affected = [n["id"] for n in api.graph.get_graph(["S11"])["nodes"] if n["type"] == "product" and n["affected"]]
        self.assertEqual((by_site["S11"]["products"], by_site["S11"]["tier"]), (affected, 2))
        self.assertEqual(by_site["P_HAM"]["products"], [p["id"] for p in api.DATA[3] if p["plant"] == "P_HAM"])
        self.assertIsNone(by_site["P_HAM"]["tier"])
        for m in r["market"]:  # real World Bank snapshot; products = BOM uses a driven material
            self.assertEqual(m["products"], [p for p in api.graph.BOM if set(api.graph.BOM[p]) & set(m["drives"])])
        self.assertEqual({m["commodity"] for m in r["market"]}, {"Crude oil, Brent", "Natural gas, Europe"})

    def test_a_failing_source_never_breaks_it(self):
        from types import SimpleNamespace
        broken = SimpleNamespace(site_alerts=lambda lat, lon: 1 / 0)
        with mock.patch.dict(sys.modules, {"backend.weather": broken}):
            self.assertEqual(api.signals_endpoint()["weather"], [])


class Trace(unittest.TestCase):
    def test_trace_endpoint(self):
        t = api.trace_endpoint("PP-DR-200")
        self.assertEqual(t["product"], "PP-DR-200")
        self.assertTrue(all(m["links"] for m in t["materials"]))
        self.assertEqual(status(lambda: api.trace_endpoint("NOPE")), (404, "unknown product NOPE"))


class Feed(unittest.TestCase):
    """GET /feed (scan of data/news_feed.json, cached) and POST /analyze {"feed_id"}."""

    def setUp(self):
        api._feed_cache.clear()

    def test_feed_relevant_first_with_contract_keys(self):
        rows = api.feed()
        keys = {"id", "date", "headline", "relevant", "supplier_id", "material", "weeks", "confidence", "method", "rationale"}
        self.assertEqual({r["id"] for r in rows}, set(api.FEED))
        self.assertTrue(all(set(r) == keys and r["method"] == "keyword" for r in rows))
        flags = [r["relevant"] for r in rows]
        self.assertEqual(flags, sorted(flags, reverse=True))
        self.assertEqual((rows[0]["id"], rows[0]["supplier_id"], rows[0]["weeks"]), ("F01", "S16", 6.0))
        json.dumps(rows, allow_nan=False)

    def test_feed_is_scanned_once_per_mode(self):
        scans = []
        fake = lambda: scans.append(os.getenv("OPENAI_API_KEY")) or [{"id": "F01"}]  # noqa: E731
        with mock.patch.object(api.news_feed, "scan_feed", side_effect=fake):
            for _ in range(3):
                self.assertEqual(api.feed(), [{"id": "F01"}])
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}):  # never called: scan_feed is faked
                api.feed(), api.feed()
            api.feed()
        self.assertEqual(scans, [None, "sk-test"])  # one keyword scan, one LLM scan, then memory

    def test_analyze_feed_item_equals_its_text(self):
        by_id = analyze(feed_id="F01")
        by_text = analyze(text=api.news_feed.text(api.FEED["F01"]))
        self.assertEqual((by_id["event"]["company_id"], by_id["event"]["weeks"]), ("S16", 6.0))
        self.assertEqual(by_id, by_text)
        self.assertFalse(analyze(feed_id="F04")["event"]["relevant"])  # noise item

    def test_precedence_text_then_feed_then_news(self):
        self.assertEqual(analyze(feed_id="F01", news_id="N1")["event"]["company_id"], "S16")
        self.assertEqual(analyze(feed_id="F01", text="Local bakery news")["event"]["company_id"], None)
        self.assertEqual(analyze(feed_id="F01", text="  ")["event"]["company_id"], "S16")  # blank text = no text
        self.assertEqual(analyze(feed_id="F01", weeks=2)["sim_no_mitigation"]["weeks"], 2)

    def test_feed_id_errors(self):
        for body, code in (({"feed_id": "F99"}, 404), ({"feed_id": "F99", "news_id": "N1"}, 404),
                           ({"feed_id": ""}, 422), ({"feed_id": "F01", "weeks": 0}, 422)):
            with self.subTest(body=body):
                c, detail = status(lambda: api.analyze_endpoint(api.AnalyzeReq(**body)))
                self.assertEqual(c, code)
        self.assertIn("feed_id", status(lambda: api.analyze_endpoint(api.AnalyzeReq()))[1])
        self.assertIsNotNone(analyze(feed_id="F99", text="Fire at Rhine Crackers: plant shut")["graph"])  # text wins


class EverySupplier(unittest.TestCase):
    """A fire at each of the 21 suppliers, for 2, 4 and 8 weeks: detected, simulated, consistent."""

    @classmethod
    def setUpClass(cls):
        cls.r = {(s["id"], w): analyze(text=f"Fire at {s['name']}: {s['city']} plant shut down", weeks=w)
                 for s in SUPPLIERS for w in (2, 4, 8)}

    def test_detected_and_simulated(self):
        for (sid, w), r in self.r.items():
            with self.subTest(sid=sid, weeks=w):
                self.assertTrue(r["event"]["relevant"])
                self.assertEqual(r["event"]["company_id"], sid)
                for k in ("sim_no_mitigation", "sim_mitigated"):
                    self.assertEqual((r[k]["disrupted"], r[k]["weeks"]), ([sid], w))
                self.assertEqual(len(r["scenario_table"]), 6)
                self.assertTrue(r["graph"]["nodes"] and r["graph"]["source"] == "csv")
                self.assertIsInstance(r["recommendation"], str)

    def test_mitigation_never_worse_and_longer_outage_never_better(self):
        for s in SUPPLIERS:
            sid = s["id"]
            lost = [self.r[(sid, w)]["sim_no_mitigation"]["total_lost_meters"] for w in (2, 4, 8)]
            with self.subTest(sid=sid):
                self.assertEqual(lost, sorted(lost))
                for w in (2, 4, 8):
                    r = self.r[(sid, w)]
                    self.assertLessEqual(r["sim_mitigated"]["total_lost_meters"], r["sim_no_mitigation"]["total_lost_meters"])

    def test_no_loss_is_said_plainly(self):
        for (sid, w), r in self.r.items():
            no, rec = r["sim_no_mitigation"], r["recommendation"]
            if not no["total_lost_meters"]:
                with self.subTest(sid=sid, weeks=w):
                    self.assertTrue(rec.startswith("No production loss"))
                    breach = no["first_safety_stock_breach_day"]
                    self.assertEqual("safety stock is breached" in rec, bool(breach))
                    self.assertTrue(all(f"{api._name(k.split('/')[0])} {api._name(k.split('/')[1])} from day {d}" in rec
                                        for k, d in breach.items()))
                    self.assertEqual(rec.count(" t "), sum(v > 0 for v in r["sim_mitigated"]["mitigation_volumes_t"].values())
                                     if breach else 0)  # top-up order only to protect a breached safety stock

    def test_recommendation_figures_come_from_sim_or_alternatives(self):
        for (sid, w), r in self.r.items():
            no, mit = r["sim_no_mitigation"], r["sim_mitigated"]
            known = ({f"{v:,}" for v in mit["mitigation_volumes_t"].values()}
                     | {str(a["ready_in_days"]) for a in r["alternatives"]}
                     | {str(d) for k in ("first_shortage_day", "first_safety_stock_breach_day")
                        for d in list(no[k].values()) + list(mit[k].values())}
                     | {f"{n:,}" for n in (no["total_lost_margin_eur"], mit["total_lost_margin_eur"],
                                           mit["mitigation_extra_cost_eur"],
                                           no["total_lost_margin_eur"] - mit["total_lost_margin_eur"])})
            with self.subTest(sid=sid, weeks=w):
                self.assertLessEqual(set(re.findall(r"(?<![\w])\d+(?:,\d{3})*", r["recommendation"])), known)

    def test_recommendation_names_every_supplier_ordered_from(self):
        for (sid, w), r in self.r.items():
            if not r["sim_no_mitigation"]["total_lost_meters"]:
                continue  # no loss: "no extra order needed" (or a top-up order), not the order list checked here
            ordered = {k.split("<-")[1] for k, t in r["sim_mitigated"]["mitigation_volumes_t"].items() if t > 0}
            with self.subTest(sid=sid, weeks=w):
                self.assertTrue(all(api._name(s) in r["recommendation"] for s in ordered))

    def test_texts_show_names_not_raw_ids(self):
        """Plant and material ids never appear in user-facing text; a supplier id only in brackets after its name."""
        names = {s["id"]: s["name"] for s in SUPPLIERS}
        for (sid, w), r in self.r.items():
            for text in [r["recommendation"]] + r["assumptions"]:
                with self.subTest(sid=sid, weeks=w, text=text):
                    self.assertIsNone(re.search(r"\b[PM]_[A-Z0-9]+", text))
                    for m in re.finditer(r"\bS\d\d\b", text):
                        self.assertTrue(text[:m.start()].endswith(f"{names[m.group()]} ("))

    def test_emails_one_per_supplier_never_to_the_disrupted_or_exposed(self):
        for (sid, w), r in self.r.items():
            with self.subTest(sid=sid, weeks=w):
                to = [m["supplier_id"] for m in r["emails"]]
                exposed = {a["supplier_id"] for a in r["alternatives"] if a["upstream_risk"]}
                self.assertLessEqual(len(to), 3)
                self.assertEqual(len(to), len(set(to)))
                self.assertFalse(set(to) & (exposed | {sid}))


if __name__ == "__main__":
    unittest.main()
