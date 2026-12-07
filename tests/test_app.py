"""Dashboard (owner D): every view renders without an exception and shows the API's own figures.
Offline: API_URL points at a closed port, so the page runs the backend in-process (its fallback);
no OpenAI key, no Neo4j, weather/prices modules hidden as in test_api.py."""
import html
import json
import os
import re
import sys
import unittest
from unittest import mock

try:
    import altair  # noqa: F401  imported before the sys.modules patch below, which would drop them again
    import pandas  # noqa: F401  (numpy cannot be loaded twice in one process)
    import streamlit as st
    from streamlit import dataframe_util
    from streamlit.testing.v1 import AppTest

    from backend import api
except ImportError:  # API-only checkout without streamlit
    AppTest = None

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "app.py")
ENV = {"API_URL": "http://127.0.0.1:9", "OPENAI_API_KEY": "", "NEO4J_URI": "", "NEWS_LIVE": ""}
OFFLINE = {"backend.weather": None, "backend.prices": None}
IDS = re.compile(r"\b(?:S\d{2}|P_[A-Z]+|M_[A-Z0-9]+|N\d|F\d{2})\b")  # supplier, plant, material, news and feed ids


def app_text(name: str):
    """A constant of app/app.py, read without running the page."""
    import ast
    with open(APP) as f:
        tree = ast.parse(f.read())
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == name for t in n.targets))


@unittest.skipIf(AppTest is None, "streamlit not installed")
class DashboardTest(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(os.environ, ENV), mock.patch.dict(sys.modules, OFFLINE)):
            p.start()
            self.addCleanup(p.stop)
        self.at = AppTest.from_file(APP, default_timeout=120).run()
        self.ok()

    def ok(self):
        self.assertFalse(self.at.exception, [e.message for e in self.at.exception])

    def page(self) -> str:
        return " ".join(h.value for h in self.at.get("html"))

    def text(self, where=None) -> str:
        """The page as a reader sees it: tags dropped, entities decoded."""
        return html.unescape(re.sub(r"<[^>]+>", "", " ".join(h.value for h in (where or self.at).get("html"))))

    def click(self, key: str):
        self.at.button(key=key).click().run()
        self.ok()

    def set(self, kind: str, key: str, value):
        getattr(self.at, kind)(key=key).set_value(value).run()
        self.ok()

    def runway(self) -> dict:
        """The stock runway's layers as DataFrames: band (grey), bars (green/amber/red), orders (diamonds), status."""
        chart = self.at.get("vega_lite_chart")[0]  # the first chart on the page
        out = {}
        for d in chart.proto.datasets:
            df = dataframe_util.convert_arrow_bytes_to_pandas_df(d.data.data)
            out["status" if "text" in df else "bars" if "kind" in df else "band" if "x2" in df else "orders"] = df
        return out

    def test_n1_figures_come_from_the_api(self):
        for weeks in (4, 2, 8):
            with self.subTest(weeks=weeks):
                self.click(f"dur_{weeks}")  # the outage-length card drives the page
                self.assertEqual(self.at.session_state.weeks, weeks)
                r = api.analyze(news_id="N1", weeks=weeks)
                a, b = r["sim_no_mitigation"], r["sim_mitigated"]
                text = self.text()
                for figure in (f"Day {min(a['first_shortage_day'].values())}", f"{a['total_lost_meters']:,} m",
                               f"€{a['total_lost_margin_eur']:,} → €{b['total_lost_margin_eur']:,}",
                               f"€{b['mitigation_extra_cost_eur']:,} extra cost",
                               f"with action: €{b['total_lost_margin_eur']:,}", f"with action: {b['total_lost_meters']:,} m"):
                    self.assertIn(figure, text)
                for no, yes in zip(r["scenario_table"][::2], r["scenario_table"][1::2]):  # one card per outage length
                    self.assertIn(f"{no['weeks']:g} weeks", text)
                    self.assertIn(f"€{no['total_lost_margin_eur']:,} → €{yes['total_lost_margin_eur']:,}", text)
        self.click("dur_4")
        text = self.text()
        for figure in ("Day 26", "€365,367 → €39,725", "€62,754 extra cost"):  # the demo case, unchanged
            self.assertIn(figure, text)
        r = api.analyze(news_id="N1", weeks=4)
        avoided = re.search(r"\(€([\d,]+) avoided\)", r["recommendation"]).group(1)  # the saving, from the API's text
        self.assertIn(f"saves €{avoided}", text)
        self.assertIn("Order from Gulf Polymers Trading + Iberia Resins", text)
        self.assertIn("Polyvest Petrochemicals their supplier in Antwerp: no PE100 and PP for 4 weeks", text)  # event line
        for q in ("When do we run out?", "What do we lose?", "What should we do?"):  # the three answers
            self.assertIn(q, text)
        self.assertEqual([t.label for t in self.at.tabs], ["Alternatives & e-mails", "Trace a product", "Signals",
                                                           "Assumptions & sources", "Ask a question"])
        self.assertEqual(self.at.text_input[0].value, r["emails"][0]["subject"])  # quote request draft, first supplier
        self.assertEqual(IDS.findall(text), [])  # names only, no ids anywhere on the page
        self.assertEqual(re.findall(r"\b(?:[Tt]ier \d|[Mm]itigat\w*|[Cc]overage|RFQ)\b", text), [])  # plain words only

    def test_runway_rows_and_the_action_toggle(self):
        r = api.analyze(news_id="N1", weeks=4)
        a, b = r["sim_no_mitigation"], r["sim_mitigated"]
        names = {n["id"]: n["name"] for n in r["graph"]["nodes"]}
        for mode, sim in (("No action", a), ("With action", b)):
            with self.subTest(mode):
                self.set("button_group", "mode", mode)
                rw = self.runway()
                self.assertEqual(list(rw["band"]["row"])[0], "Polyvest Petrochemicals stops")  # the supplier's own outage
                status = dict(zip(rw["status"]["row"], rw["status"]["text"]))
                red = rw["bars"][rw["bars"]["kind"] == "shortage"]
                for key in a["inventory_coverage_days"]:  # one row per affected plant + material
                    plant, mat = key.split("/")
                    row = f"{names[plant]} · {names[mat]}"
                    day = sim["first_shortage_day"].get(key)
                    self.assertEqual(status[row], f"runs out day {day}" if day is not None else "covered")
                    self.assertEqual(list(red[red["row"] == row]["x"]), [day] if day is not None else [])
                if mode == "With action":  # the emergency orders arrive on the alternatives' ready day
                    self.assertEqual(set(rw["orders"]["x"]), {9})
                else:
                    self.assertNotIn("orders", rw)
        self.assertEqual(len(red), 1)  # with action only Werk Hamm's PE100 is still short, from day 38
        self.assertEqual(list(red["x"]), [38])

    def test_vinylis_two_weeks_is_covered(self):
        self.set("button_group", "src", "Risk feed")
        self.click("pick_F03")  # river flooding at Vinylis Chemicals, PVC, two weeks
        self.assertEqual(self.at.session_state.weeks, 2)  # the feed item's own outage length
        text = self.text()
        for words in ("Vinylis Chemicals their supplier in Schkopau: no PVC-U for 2 weeks", "No shortage",
                      "2 weeks· as in the news€0 → €0", "Order from Silesia Resins"):
            self.assertIn(words, text)
        chain = self.at.get("graphviz_chart")[0].proto.spec  # the affected chain ends in pipe that is still made
        self.assertEqual((chain.count("no pipe lost</B>"), chain.count("pipe we can't make</B>")), (2, 0))
        rw = self.runway()
        self.assertEqual(set(rw["status"]["text"]) - {"2 weeks"}, {"covered"})
        self.assertNotIn("shortage", set(rw["bars"]["kind"]))
        for _, band in rw["band"].iloc[1:].iterrows():  # the stock lasts beyond the plant's supply gap
            self.assertGreater(rw["bars"][rw["bars"]["row"] == band["row"]]["x2"].max(), band["x2"])

    def test_watchlist_shows_without_any_news_event(self):
        from backend import prices
        st.cache_data.clear()  # watch() is cached per process
        self.addCleanup(st.cache_data.clear)
        with mock.patch.dict(sys.modules, {"backend.prices": prices}):  # real World Bank snapshot
            self.at = AppTest.from_file(APP, default_timeout=120).run()
            self.click("pick_N2")  # a false alarm: no supplier hit
        page = self.page()
        self.assertIn("Watchlist: weather and raw-material prices across our whole network", page)
        for m in prices.market_indicators():
            self.assertIn(f"<b>{m['commodity']}</b>: ${m['price']:,.2f}", page)
            self.assertIn(f"{m['change_12m_pct']:+g}% in 12 months", page)
        self.assertIn('<span class="tip">PE100 pressure pipe 110mm SDR11<br>', page)  # Brent -> PE100/PP products (bom.csv), on hover
        self.assertIn("can hit 5 of our 7 products", page)

    def test_watchlist_in_plain_words(self):
        alert = {"alert": "heavy snow: 25 cm on 2026-12-09", "value": 25.0, "date": "2026-12-09", "source": "open-meteo",
                 "site_id": "S11", "name": "Polyvest Petrochemicals", "type": "supplier", "tier": 2,
                 "products": ["PE100-110", "PP-DR-200"]}
        st.cache_data.clear()  # watch() is cached per process
        self.addCleanup(st.cache_data.clear)
        with mock.patch.object(api, "signals_endpoint", lambda: {"weather": [alert], "market": []}):
            self.at = AppTest.from_file(APP, default_timeout=120).run()
            self.ok()
        text = self.text()
        self.assertIn("Heavy snow at Polyvest Petrochemicals (their supplier), 9 Dec", text)
        self.assertIn("25 cm · can hit 2 of our 7 products", text)
        self.assertIn('<span class="tip">PE100 pressure pipe 110mm SDR11<br>PP drain pipe 200mm</span>', self.page())  # names on hover
        self.assertNotRegex(text, r"\b[Tt]ier \d|PE100-110|PP-DR-200")

    def test_false_alarms_show_no_impact(self):
        for nid in ("N2", "N3", "N4"):
            with self.subTest(nid):
                self.click(f"pick_{nid}")
                text = self.text()
                self.assertIn("No impact", text)
                self.assertIn("No supply risk for our network", text)
                self.assertIn(app_text("FALSE_ALARMS")[nid], text)  # the plain explanation
                self.assertIn("→ No impact", self.text(self.at.sidebar))  # the card shows the result
                self.assertEqual([t.label for t in self.at.tabs],
                                 ["Why no alert", "Signals", "Trace a product", "Ask a question"])

    def test_news_cards_in_plain_words(self):
        side = self.text(self.at.sidebar)
        for i, n in ((n["id"], n) for n in api.news()):
            self.assertIn(n["headline"].split(";")[0], side)
        self.assertEqual(side.count("Real disruption"), 1)
        self.assertEqual(side.count("Test news – should be ignored"), 3)
        self.assertIn("→ Affects 2 plants", side)  # N1, analysed at start
        self.assertEqual(IDS.findall(side), [])

    def test_feed_item_custom_text_and_reset(self):
        self.set("button_group", "src", "Risk feed")
        self.assertEqual(self.at.session_state.weeks, 6)  # F01, the first feed item: its own outage length
        text = self.text()
        self.assertIn("Rhine Crackers", text)
        self.assertIn("6 weeks· as in the news", text)
        for w in (2, 4, 6, 8):
            self.assertIn(f"{w} weeks", text)
        self.click("dur_4")  # the 6-week card keeps its figures
        r6 = api.analyze(feed_id="F01", weeks=6)
        self.assertIn(f"€{r6['sim_no_mitigation']['total_lost_margin_eur']:,} → "
                      f"€{r6['sim_mitigated']['total_lost_margin_eur']:,}", self.text())
        self.set("button_group", "src", "Paste text")
        self.set("text_area", "custom", "Fire at Polyvest Petrochemicals, outage of six weeks")
        self.assertIn("Polyvest Petrochemicals", self.page())
        self.click("reset")  # Back to the demo event
        self.assertEqual((self.at.session_state.news, self.at.session_state.weeks, self.at.session_state.src),
                         ("N1", 4, "Demo news"))

    def test_feed_duration_is_capped_at_52_weeks(self):
        long = [dict(f, weeks=104.0) if f["id"] == "F01" else f for f in api.feed()]  # e.g. a live headline: "two years"
        st.cache_data.clear()  # feed() is cached per process
        self.addCleanup(st.cache_data.clear)
        with mock.patch.object(api, "feed", return_value=long):
            self.at = AppTest.from_file(APP, default_timeout=120).run()
            self.set("button_group", "src", "Risk feed")
        self.assertEqual(self.at.session_state.weeks, 52)  # /analyze rejects more than 52
        self.assertIn("52 weeks", self.text())

    def test_supplier_emails_open_from_the_answer(self):
        r = api.analyze(news_id="N1", weeks=4)
        self.click("see_mails")
        self.assertEqual([t.value for t in self.at.text_input if t.key.startswith("dlg_")], [r["emails"][0]["subject"]])

    def test_signals_mark_this_outage(self):
        watch = {"weather": [{"alert": "ILLUSTRATIVE storm and flood warning: 110 km/h gusts", "value": 110.0,
                              "date": "2026-12-09", "source": "illustrative", "site_id": "S11", "name": "Polyvest Petrochemicals",
                              "type": "supplier", "tier": 2, "products": ["PE100-110"]},
                             {"alert": "Heavy rain: 30 mm", "value": 30.0, "date": "2026-12-08", "source": "open-meteo",
                              "site_id": "S10", "name": "AsiaPoly Export", "type": "supplier", "tier": 1, "products": []}],
                 "market": [{"commodity": "Crude oil, Brent", "unit": "$/bbl", "month": "2026-11", "price": 95.3,
                             "change_3m_pct": 4.8, "change_12m_pct": 49.8, "alert": "Brent +49.8%",
                             "drives": ["M_PE100"], "products": ["PE100-110"]},
                            {"commodity": "Natural gas, Europe", "unit": "$/mmbtu", "month": "2026-11", "price": 28.37,
                             "change_3m_pct": 34.4, "change_12m_pct": 172.3, "alert": "gas", "drives": ["M_PVC"],
                             "products": ["PVC-SW-160"]}]}
        prices = [{"material": "M_PE100", "price_eur_t": 1440.0, "change_pct": 20.0, "alert": "PE100 granulate +20%"}]
        st.cache_data.clear()  # analyze() and watch() are cached per process
        self.addCleanup(st.cache_data.clear)
        with mock.patch.object(api, "extras", lambda g, m: ([], prices, [])), \
                mock.patch.object(api, "signals_endpoint", lambda: watch):
            self.at = AppTest.from_file(APP, default_timeout=120).run()
            self.ok()
        items = [re.sub(r"<[^>]+>", "", x) for x in re.findall(r"<li>.*?</li>", self.page())]
        mark = {x.split(":")[0].split(" at ")[0]: x.startswith("This outage") for x in items
                if "Polyvest" in x or "AsiaPoly" in x or "Brent" in x or "Natural gas" in x}
        self.assertEqual(sum(mark.values()), 2, mark)  # Polyvest storm and Brent (drives PE100); not AsiaPoly, not gas
        self.assertTrue(any(x.startswith("This outage") and "Polyvest" in x for x in items))
        self.assertTrue(any(x.startswith("This outage") and "Brent" in x for x in items))
        self.assertIn("Polymer prices: PE100 €1,440/t (+20%)", self.text())
        self.assertNotIn("info only", self.text())

    def test_chat_answers_in_the_ask_tab(self):
        self.at.chat_input[0].set_value("What if our main polymer granulate supplier cannot deliver for four weeks?").run()
        self.ok()
        self.assertEqual(len(self.at.chat_message), 2)
        self.at.button(key="example1").click().run()  # "Which products depend on Polyvest Petrochemicals?"
        self.ok()
        self.assertEqual(len(self.at.chat_message), 4)
        self.assertIn("Polyvest Petrochemicals", self.at.chat_message[3].markdown[0].value)

    def test_trace_a_product(self):
        t = api.trace_endpoint("PE100-110")  # N1's most affected product is preselected
        page = self.page()
        self.assertIn(f"<b>{t['name']}</b> is made at {t['plant_name']}", page)
        self.assertIn("It depends on Polyvest Petrochemicals, which is down.", page)
        tree = next(h.value for h in self.at.get("html") if 'class="tree"' in h.value)
        for x in (x for m in t["materials"] for x in m["links"]):
            self.assertIn(x["src_name"], tree)
        marks = sum(len(m["links"]) for m in t["materials"])
        self.assertEqual(tree.count('title="confirmed">✓') + tree.count('title="not confirmed">?'), marks)
        self.assertEqual(tree.count('title="not confirmed">?'),
                         sum(not x["verified"] for m in t["materials"] for x in m["links"]))
        self.set("selectbox", "trace_PE100-110", "PVC-SW-160")
        self.assertIn("The current event does not reach this product.", self.page())

    def test_map_hover_says_what_the_event_does(self):
        r = api.analyze(news_id="N1", weeks=4)
        self.set("segmented_control", "net_view", "Map")
        deck = self.at.get("deck_gl_json_chart")[0].proto
        self.assertIn("<b>{name}</b> · {role}", json.loads(deck.tooltip)["html"])
        tips = {d["name"]: d["body"] for d in json.loads(deck.json)["layers"][0]["data"]}
        self.assertEqual(len(tips), sum(n["lat"] is not None for n in r["graph"]["nodes"]))  # every site, none cut off
        self.assertTrue(tips["Polyvest Petrochemicals"].startswith(
            "STOPPED for 4 weeks\nNews: Polyvest Petrochemicals halts Antwerp polyolefin site"))
        day = r["sim_no_mitigation"]["first_shortage_day"]["P_HAM/M_PE100"]
        self.assertIn(f"Hit by the Polyvest Petrochemicals outage\nPE100: runs out on day {day} if we do nothing",
                      tips["Werk Hamm"])
        ready = {x["material"]: x["ready_in_days"] for x in r["alternatives"] if x["supplier_id"] == "S08"}
        self.assertIn(f"Can step in: PP in {ready['M_PP']} days, PE100 in {ready['M_PE100']} days",
                      tips["Gulf Polymers Trading"])
        self.assertEqual(tips["Nordlyst Polyolefins"], "Not affected by this event")


if __name__ == "__main__":
    unittest.main()
