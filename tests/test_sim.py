"""Invariants of sim.py on the synthetic data. Run from the repo root: .venv/bin/python -m unittest -v"""
import unittest

import sim

DATA = sim.load()
SUPPLIERS = sorted({e["src"] for e in DATA[1]})  # every supplier that ships to someone
WEEKS = (2, 4, 8)


def run(sid, weeks, mitigate=False):
    return sim.simulate(sid, weeks, mitigate, DATA)


class Invariants(unittest.TestCase):
    def test_no_disruption_no_loss(self):
        for d in ([], "S10"):  # nothing, or a supplier we do not buy from yet
            r = run(d, 8)
            self.assertEqual((r["total_lost_meters"], r["total_lost_margin_eur"], r["affected_paths"]), (0, 0, []))

    def test_longer_outage_never_reduces_loss(self):
        for sid in SUPPLIERS:
            for mit in (False, True):
                with self.subTest(sid=sid, mitigate=mit):
                    m = [run(sid, w, mit)["total_lost_meters"] for w in WEEKS]
                    self.assertEqual(m, sorted(m))

    def test_mitigation_never_increases_loss(self):
        for sid in SUPPLIERS:
            for w in WEEKS:
                with self.subTest(sid=sid, weeks=w):
                    self.assertLessEqual(run(sid, w, True)["total_lost_meters"], run(sid, w, False)["total_lost_meters"])

    def test_verified_only_never_exceeds_with_inferred(self):
        for sid in SUPPLIERS:
            with self.subTest(sid=sid):
                s = sim.sensitivity(sid, 4, DATA)
                self.assertGreaterEqual(s["delta_meters"], 0)
                self.assertGreaterEqual(s["delta_margin_eur"], 0)
                if not s["inferred_edges"]:
                    self.assertEqual(s["delta_meters"], 0)

    def test_upstream_tier_hits_later(self):
        def onset(sid):
            return min(p["onset_day"] for p in run(sid, 4)["affected_paths"])
        self.assertLess(onset("S11"), onset("S16"))  # Tier-2 before Tier-3
        self.assertLess(onset("S16"), onset("S17"))  # Tier-3 before its own feedstock
        self.assertLess(onset("S13"), onset("S18"))

    def test_unknown_supplier_raises(self):
        for bad in ("S99", ["S11", "XX"]):
            with self.assertRaises(ValueError):
                run(bad, 4)


class N1Numbers(unittest.TestCase):
    """Demo figures (README.md, CLAUDE.md CONTRACT, DEMO.md): a change here must be deliberate."""

    def test_polyvest_4_weeks(self):
        a, b = run("S11", 4), run("S11", 4, True)
        self.assertEqual((a["total_lost_meters"], a["total_lost_margin_eur"]), (165181, 365367))
        self.assertEqual((b["total_lost_meters"], b["total_lost_margin_eur"], b["mitigation_extra_cost_eur"]), (14941, 39725, 62754))
        self.assertEqual(a["inventory_coverage_days"]["P_HAM/M_PE100"], 8.0)
        self.assertEqual(a["first_shortage_day"]["P_HAM/M_PE100"], 26)


class Chains(unittest.TestCase):
    def test_chain_runs_from_disrupted_to_plant(self):
        for sid in SUPPLIERS:
            for p in run(sid, 4)["affected_paths"]:
                with self.subTest(sid=sid, path=p["chain"]):
                    self.assertEqual((p["chain"][0], p["chain"][-2], p["chain"][-1]), (sid, p["via"], p["plant"]))

    def test_verified_flag(self):
        flags = {(p["plant"], p["material"], p["via"]): p["verified"] for p in run("S11", 4)["affected_paths"]}
        self.assertTrue(flags[("P_HAM", "M_PE100", "S01")])
        self.assertFalse(flags[("P_POZ", "M_PE100", "S02")])  # Baltic <- Polyvest is inferred
        # Tier-3: Rhine Crackers reaches Rhein Polymer via Polyvest (verified) and via Nordlyst (inferred)
        p = next(p for p in run("S16", 4)["affected_paths"] if (p["plant"], p["material"], p["via"]) == ("P_HAM", "M_PE100", "S01"))
        self.assertEqual(p["chain"], ["S16", "S11", "S01", "P_HAM"])
        self.assertFalse(p["verified"])

    def test_inferred_links_used(self):
        self.assertEqual(run("S11", 4)["inferred_links_used"], ["S11->S02 M_PE100", "S11->S02 M_PP"])
        self.assertIn("S16->S12 M_PE100", run("S16", 4)["inferred_links_used"])
        self.assertEqual(run("S13", 4)["inferred_links_used"], [])


class StockSeries(unittest.TestCase):
    def test_runway_series(self):
        for w in WEEKS:
            for mit in (False, True):
                r = run("S11", w, mit)
                with self.subTest(weeks=w, mitigate=mit):
                    self.assertEqual(set(r["stock_t_by_day"]), set(r["inventory_coverage_days"]))
                    for k, s in r["stock_t_by_day"].items():
                        self.assertEqual(len(s), int(w * 7) + 61)
                        self.assertEqual(s, sorted(s, reverse=True))  # stock is never refilled
                        if k in r["first_shortage_day"]:
                            self.assertEqual(s[r["first_shortage_day"][k]], 0.0)


    def test_supply_is_lost_for_exactly_weeks_times_7_days(self):
        """Off-by-one guard: each loss lasts [onset, onset + weeks*7), i.e. 28 days for 4 weeks, not 29.
        Counted as the days the stock falls, on pairs that never run out (a shortage clips the series at 0)."""
        for sid in SUPPLIERS:
            for w in WEEKS:
                r = run(sid, w)
                for k, s in r["stock_t_by_day"].items():
                    if k in r["first_shortage_day"]:
                        continue
                    plant, mat = k.split("/")
                    onsets = {p["onset_day"] for p in r["affected_paths"] if (p["plant"], p["material"]) == (plant, mat)}
                    expected = set().union(*(range(on, on + w * 7) for on in onsets))
                    prev = [round(float(DATA[2][(plant, mat)]["stock_t"]), 1)] + s[:-1]
                    falling = {d for d, (a, b) in enumerate(zip(prev, s)) if b < a}
                    with self.subTest(sid=sid, weeks=w, pair=k):
                        self.assertEqual(falling, expected)


class Tables(unittest.TestCase):
    def test_scenario_table(self):
        rows = sim.scenario_table("S11", DATA)
        self.assertEqual([(r["weeks"], r["mitigation"]) for r in rows],
                         [(w, m) for w in (2.0, 4.0, 8.0) for m in (False, True)])
        for r in rows:
            full = run("S11", r["weeks"], r["mitigation"])
            self.assertEqual(r, {"weeks": r["weeks"], "mitigation": r["mitigation"], **{k: full[k] for k in sim.SUMMARY}})

    def test_sensitivity_n1(self):
        s = sim.sensitivity("S11", 4, DATA)
        self.assertEqual((s["with_inferred_meters"], s["verified_only_meters"], s["delta_meters"]), (165181, 105152, 60029))
        self.assertEqual(s["delta_margin_eur"], s["with_inferred_margin_eur"] - s["verified_only_margin_eur"])
        self.assertEqual(s["inferred_edges"], ["S11->S02 M_PE100", "S11->S02 M_PP"])


if __name__ == "__main__":
    unittest.main()
