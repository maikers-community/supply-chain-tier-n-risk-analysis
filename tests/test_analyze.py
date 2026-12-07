"""/analyze end to end on data/news_events.json, offline (no OpenAI key, no Neo4j).
Run from the repo root: .venv/bin/python -m unittest -v   (pytest also collects these)
"""
import json
import os
import re
import time
import unittest
from collections import Counter
from unittest import mock

os.environ.pop("OPENAI_API_KEY", None)
os.environ.pop("NEO4J_URI", None)

import sim  # noqa: E402
from backend import api  # noqa: E402

KEYS = {"event", "graph", "sim_no_mitigation", "sim_mitigated", "alternatives", "emails", "assumptions",
        "scenario_table", "sensitivity", "weather", "prices", "market", "recommendation"}
EVENT_KEYS = {"relevant", "company_id", "company_name", "location", "materials", "weeks", "confidence", "rationale"}


def analyze(**body):
    """Through the endpoint function, then a JSON round trip (what the dashboard receives)."""
    return json.loads(json.dumps(api.analyze_endpoint(api.AnalyzeReq(**body))))


class N1Polyvest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t = time.perf_counter()
        cls.r = analyze(news_id="N1")
        cls.seconds = time.perf_counter() - t

    def test_shape_and_speed(self):
        self.assertEqual(set(self.r), KEYS)
        self.assertEqual(set(self.r["event"]), EVENT_KEYS)
        self.assertLess(self.seconds, 3)

    def test_event(self):
        ev = self.r["event"]
        self.assertTrue(ev["relevant"])
        self.assertEqual((ev["company_id"], ev["weeks"], ev["materials"]), ("S11", 4.0, ["M_PE100", "M_PP"]))
        self.assertEqual(ev["location"], "Antwerp")

    def test_figures_come_from_sim(self):
        self.assertEqual(self.r["sim_no_mitigation"], json.loads(json.dumps(sim.simulate("S11", 4, mitigate=False))))
        self.assertEqual(self.r["sim_mitigated"], json.loads(json.dumps(sim.simulate("S11", 4, mitigate=True))))
        self.assertLess(self.r["sim_mitigated"]["total_lost_meters"], self.r["sim_no_mitigation"]["total_lost_meters"])

    def test_graph_traces_tier2_to_products_with_inferred_link(self):
        g = self.r["graph"]
        hit = {n["id"] for n in g["nodes"] if n["affected"]}
        self.assertTrue({"S11", "S01", "S02", "P_HAM", "P_POZ", "PE100-110", "PP-DR-110"} <= hit)
        self.assertNotIn("PVC-SW-160", hit)
        inferred = {(e["src"], e["dst"]) for e in g["edges"] if e["affected"] and not e["verified"]}
        self.assertEqual(inferred, {("S11", "S02")})

    def test_graph_has_material_nodes_product_to_materials(self):
        g = self.r["graph"]
        types = Counter(n["type"] for n in g["nodes"])
        self.assertEqual(types, {"supplier": 16, "plant": 2, "material": 7, "product": 7})  # CONTRACT: N1 32 nodes
        bom = [e for e in g["edges"] if e["src"].startswith("M_")]
        self.assertEqual((len(g["edges"]), len(bom)), (64, 23))  # 41 supply + plant->product, 23 BOM lines
        self.assertTrue(all(e["evidence"] == "bill of materials" and e["verified"] and e["share"] is None for e in bom))
        mats = {n["id"]: n for n in g["nodes"] if n["type"] == "material"}
        self.assertEqual({m for m, n in mats.items() if n["affected"]}, {"M_PE100", "M_PP"})
        self.assertTrue(all(n["tier"] is None and n["lat"] is None for n in mats.values()))
        into = {e["src"] for e in bom if e["dst"] == "PE100-110"}
        self.assertEqual(into, {"M_PE100", "M_MB", "M_PACK"})  # bom.csv
        self.assertEqual({e["src"] for e in bom if e["dst"] == "PE100-110" and e["affected"]}, {"M_PE100"})

    def test_assumptions_fixed_plus_one_per_inferred_edge(self):
        n_inferred = sum(e["affected"] and not e["verified"] for e in self.r["graph"]["edges"])
        a = self.r["assumptions"]
        self.assertEqual(a[: len(api.ASSUMPTIONS)], api.ASSUMPTIONS)
        self.assertEqual(len(a), len(api.ASSUMPTIONS) + n_inferred)
        self.assertTrue(all("Polyvest Petrochemicals (S11) -> Baltic Compounds (S02)" in x for x in a[len(api.ASSUMPTIONS):]))

    def test_alternatives_ranked(self):
        alts = self.r["alternatives"]
        self.assertTrue(alts)
        self.assertEqual([a["rank"] for a in alts], list(range(1, len(alts) + 1)))
        self.assertEqual(alts, sorted(alts, key=lambda a: (a["ready_in_days"], a["price_eur_t"])))
        self.assertTrue(all(a["supplier_id"] != "S11" and a["material"] in {"M_PE100", "M_PP"} for a in alts))
        self.assertFalse(any(a["upstream_risk"] for a in alts))  # no alternative buys from Polyvest
        by_id = {(a["supplier_id"], a["material"]): a for a in alts}
        self.assertFalse(by_id[("S08", "M_PE100")]["needs_qualification"])  # Gulf: immediate
        self.assertTrue(by_id[("S22", "M_PE100")]["needs_qualification"])  # Adria: 45 days qualification

    def test_one_email_per_top_supplier(self):
        mails = self.r["emails"]
        self.assertEqual([m["supplier_id"] for m in mails], ["S08", "S09", "S22"])  # S08 once, with both materials
        for m in mails:
            mats = [a["material"] for a in self.r["alternatives"] if a["supplier_id"] == m["supplier_id"]]
            self.assertEqual((m["materials"], m["material"]), (mats, mats[0]))
            self.assertTrue(m["subject"] and m["body"])

    def test_scenario_table_and_sensitivity(self):
        self.assertEqual(self.r["scenario_table"], json.loads(json.dumps(sim.scenario_table("S11"))))
        self.assertEqual(self.r["sensitivity"], json.loads(json.dumps(sim.sensitivity("S11", 4.0))))
        row = next(x for x in self.r["scenario_table"] if (x["weeks"], x["mitigation"]) == (4.0, False))
        self.assertEqual(row["total_lost_meters"], self.r["sim_no_mitigation"]["total_lost_meters"])
        s = self.r["sensitivity"]
        self.assertEqual(s["inferred_edges"], self.r["sim_no_mitigation"]["inferred_links_used"])
        self.assertGreater(s["delta_margin_eur"], 0)  # part of the N1 loss rests on the inferred Baltic link

    def test_recommendation_uses_only_sim_and_alternative_figures(self):
        rec, no, mit = self.r["recommendation"], self.r["sim_no_mitigation"], self.r["sim_mitigated"]
        self.assertTrue(rec.startswith("Order from Gulf Polymers Trading (S08): 297 t PE100 + 195 t PP, ready in 9 days"))
        self.assertTrue(rec.endswith("; remaining shortage: Werk Hamm PE100 granulate from day 38."))
        self.assertIn("Inferred (unverified) link used: Polyvest Petrochemicals (S11) -> Baltic Compounds (S02), "
                      "PE100 granulate, share 40% (inferred: customs/shipping data)", self.r["assumptions"])
        for n in (no["total_lost_margin_eur"], mit["total_lost_margin_eur"], mit["mitigation_extra_cost_eur"],
                  no["total_lost_margin_eur"] - mit["total_lost_margin_eur"]):
            self.assertIn(f"€{n:,}", rec)
        nums = set(re.findall(r"(?<![\w])\d+(?:,\d{3})*", rec))  # standalone figures, not ids like S08 or PE100
        known = {f"{v:,}" for v in mit["mitigation_volumes_t"].values()} | \
                {str(a["ready_in_days"]) for a in self.r["alternatives"]} | \
                {str(d) for d in mit["first_shortage_day"].values()} | \
                {f"{n:,}" for n in (no["total_lost_margin_eur"], mit["total_lost_margin_eur"], mit["mitigation_extra_cost_eur"],
                                    no["total_lost_margin_eur"] - mit["total_lost_margin_eur"])}
        self.assertLessEqual(nums, known)

    def test_suppliers_ready_after_the_outage_named_briefly(self):
        rec = analyze(feed_id="F01", weeks=6)["recommendation"]  # Rhine Crackers, 6 weeks = 42 days
        self.assertIn("; Iberia Resins (S09): 300 t PE100, ready in 10 days; later, ready only after the outage: "
                      "Adria Polyolefins (S22), Egeus Polymers (S23), AsiaPoly Export (S10) (needs qualification). ", rec)

    def test_extracted_duration_capped_at_52_weeks(self):
        r = analyze(text="Fire at Polyvest Petrochemicals: Antwerp plant shut down for 2000 weeks")
        self.assertEqual((r["event"]["weeks"], r["sim_no_mitigation"]["weeks"], r["sim_mitigated"]["weeks"]), (52.0,) * 3)
        self.assertEqual(r["sensitivity"]["weeks"], 52.0)
        cap = "Outage of 2000 weeks capped at 52 weeks for the simulation."
        self.assertIn(cap, r["assumptions"])
        self.assertTrue(r["event"]["rationale"].endswith(cap))
        self.assertEqual(len(r["sim_no_mitigation"]["stock_t_by_day"]["P_HAM/M_PE100"]), 52 * 7 + 61)

    def test_weeks_override(self):
        two, eight = analyze(news_id="N1", weeks=2), analyze(news_id="N1", weeks=8)
        self.assertLess(two["sim_no_mitigation"]["total_lost_meters"], eight["sim_no_mitigation"]["total_lost_meters"])


class NoFalseAlarms(unittest.TestCase):
    def test_n2_n3_n4_not_relevant(self):
        for nid in ("N2", "N3", "N4"):  # strike, snow warning, unrelated company
            with self.subTest(nid):
                r = analyze(news_id=nid)
                self.assertEqual(set(r), KEYS)
                self.assertFalse(r["event"]["relevant"])
                self.assertIsNone(r["event"]["company_id"])
                self.assertIsNone(r["sim_no_mitigation"])
                self.assertIsNone(r["graph"])
                self.assertIsNone(r["scenario_table"])
                self.assertIsNone(r["sensitivity"])
                self.assertIsNone(r["recommendation"])
                self.assertEqual((r["weather"], r["prices"], r["market"]), ([], [], []))
                self.assertEqual((r["alternatives"], r["emails"]), ([], []))
                self.assertTrue(r["event"]["rationale"])

    def test_short_disruption_at_known_supplier_not_relevant(self):
        for text in ("One-day strike halts Polyvest Petrochemicals Antwerp site",
                     "Heavy snow: Alpen Filler shuts Salzburg quarry for two days"):
            with self.subTest(text):
                self.assertFalse(analyze(text=text)["event"]["relevant"])


class UpstreamRisk(unittest.TestCase):
    def test_tier3_outage_flags_alternative_fed_by_it(self):
        r = analyze(text="Fire at Rhine Crackers: Rotterdam cracker shut for six weeks")
        self.assertEqual((r["event"]["company_id"], r["event"]["weeks"]), ("S16", 6.0))
        flagged = {a["supplier_id"] for a in r["alternatives"] if a["upstream_risk"]}
        self.assertEqual(flagged, {"S08"})  # Gulf buys from Nordlyst S12, which depends on S16 (inferred)
        self.assertNotIn("S08", {m["supplier_id"] for m in r["emails"]})
        self.assertTrue(any("(S16) -> Nordlyst Polyolefins (S12)" in x for x in r["assumptions"]))


class Errors(unittest.TestCase):
    def test_unknown_news_and_supplier_404(self):
        for call in (lambda: api.analyze_endpoint(api.AnalyzeReq(news_id="N9")),
                     lambda: api.simulate_endpoint(api.SimulateReq(supplier_id="S99"))):
            with self.assertRaises(api.HTTPException) as cm:
                call()
            self.assertEqual(cm.exception.status_code, 404)

    def test_internal_error_is_500_not_404(self):
        with mock.patch.object(api.sim, "simulate", side_effect=KeyError("P_XYZ")):
            with self.assertRaises(api.HTTPException) as cm:
                api.analyze_endpoint(api.AnalyzeReq(news_id="N1"))
        self.assertEqual(cm.exception.status_code, 500)
        self.assertIn("KeyError", cm.exception.detail)


if __name__ == "__main__":
    unittest.main()
