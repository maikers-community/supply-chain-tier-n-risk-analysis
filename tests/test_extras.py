"""Optional weather/prices sources (A's backend/weather.py, backend/prices.py) can never break /analyze.
Fake modules are injected into sys.modules, so these tests stay offline whatever A ships."""
import sys
import time
import types
import unittest
from unittest import mock

from backend import api

N1_SITES = {"S11", "S01", "S02", "P_HAM", "P_POZ"}  # affected suppliers and plants for N1


def module(**fns):
    m = types.ModuleType("fake")
    m.__dict__.update(fns)
    return m


def analyze_with(weather=None, prices=None):
    with mock.patch.dict(sys.modules, {"backend.weather": weather, "backend.prices": prices}):
        return api.analyze(news_id="N1")


class Extras(unittest.TestCase):
    def test_missing_modules_give_empty_lists(self):
        r = analyze_with(None, None)  # None in sys.modules = ImportError
        self.assertEqual((r["weather"], r["prices"]), ([], []))
        self.assertEqual(r["sim_no_mitigation"]["total_lost_meters"], 165181)

    def test_working_modules(self):
        alert = {"alert": "heavy snow", "value": 25.0, "date": "2026-12-09"}
        r = analyze_with(module(site_alerts=lambda lat, lon: [alert]),
                         module(price_alerts=lambda: [{"material": "M_PE100", "price_eur_t": 1265.0, "change_pct": 5.4, "alert": "up"},
                                                      {"material": "M_PVC", "price_eur_t": 900.0, "change_pct": 1.0, "alert": "flat"}]))
        self.assertEqual({w["supplier_id"] for w in r["weather"]}, N1_SITES)
        self.assertTrue(all(w["name"] and w["alert"] == "heavy snow" for w in r["weather"]))
        self.assertEqual([p["material"] for p in r["prices"]], ["M_PE100"])  # PVC is not affected by N1

    def test_broken_modules_give_empty_lists(self):
        def boom(*a):
            raise RuntimeError("Open-Meteo down")
        for w, p in ((module(site_alerts=boom), module(price_alerts=boom)),        # raises
                     (module(), module()),                                       # function missing
                     (module(site_alerts=lambda *a: "junk"), module(price_alerts=lambda: None)),  # bad return
                     (module(get_risk=lambda *a: {"source": "x", "alerts": ["snow"]}), module())):  # only the dict-shaped get_risk
            with self.subTest(w=w, p=p):
                r = analyze_with(w, p)
                self.assertEqual((r["weather"], r["prices"]), ([], []))
                self.assertEqual(len(r["alternatives"]), 8)

    def test_slow_source_is_cut_off(self):
        def slow(*a):
            time.sleep(1.5)
            return [{"alert": "late", "value": 1.0, "date": "x"}]
        with mock.patch.object(api, "EXT_TIMEOUT", 0.2):
            t = time.perf_counter()
            r = analyze_with(module(site_alerts=slow), module(price_alerts=slow))
            self.assertLess(time.perf_counter() - t, 1.0)
        self.assertEqual((r["weather"], r["prices"]), ([], []))


if __name__ == "__main__":
    unittest.main()
