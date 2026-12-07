"""Supply Chain Investigator (chat agent) and the rules-mode chat. NO API key and NO network: the LLM is a scripted fake
of events.llm_chat, weather is faked. Run from the repo root: python -m pytest tests/test_agent.py -q
"""
import json
import os
import unittest
from unittest import mock

os.environ.pop("OPENAI_API_KEY", None)
os.environ.pop("WEATHER_DEMO", None)

import sim  # noqa: E402
from backend import chat, events  # noqa: E402

OLD_KEYS = {"answer", "evidence", "verified_facts", "inferred_dependencies", "assumptions", "scenario"}
NEW_KEYS = {"steps", "method", "duration_s", "all_facts"}
SECTIONS = ("Verified facts", "Inferred dependencies", "Assumptions")
OOS = ("Our data does not contain that", "Das enthalten unsere Daten nicht")  # answered in the language of the question


def calls(*tool_calls):
    """An LLM reply that asks for tool calls: calls(("find_entity", {"text": "x"}), ...)."""
    return {"content": None, "usage": {},
            "tool_calls": [{"id": f"call_{n}_{i}", "name": n, "arguments": json.dumps(a)} for i, (n, a) in enumerate(tool_calls)]}


def final(text):
    return {"content": text, "tool_calls": [], "usage": {}}


class FakeLLM:
    """Scripted events.llm_chat. Each reply: a dict (calls()/final()), a str (final answer) or a function of
    (messages, tool_choice). Records every request."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, messages, tools=None, tool_choice="auto", timeout=None):
        self.requests.append({"messages": list(messages), "tool_choice": tool_choice, "tools": tools})
        r = self.replies.pop(0) if self.replies else "No more scripted replies."
        r = r(messages, tool_choice) if callable(r) else r
        return final(r) if isinstance(r, str) else r


def run_agent(question, fake):
    """chat.answer in agent mode: a (dummy) key is set, the LLM is the fake, a real LLM or network call fails the test."""
    no_llm_json = mock.Mock(side_effect=AssertionError("llm_json must not be called by the agent"))
    with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}), mock.patch.object(events, "llm_chat", fake), \
            mock.patch.object(events, "llm_json", no_llm_json), \
            mock.patch.object(chat, "_site_weather", lambda lat, lon: ("open-meteo", [])):
        return chat.answer(question)


class AgentLoop(unittest.TestCase):
    def test_tools_run_in_order_and_see_each_result(self):
        lost = f"€{sim.simulate('S11', 6, mitigate=False)['total_lost_margin_eur']:,}"
        text = f"Polyvest feeds Rhein Polymer Handel (verified) and Baltic Compounds (inferred); without mitigation we lose {lost} margin."
        fake = FakeLLM(calls(("find_entity", {"text": "Polyvest"})),
                       calls(("simulate", {"supplier_id": "S11", "weeks": 6})), text)
        r = run_agent("Investigate Polyvest Petrochemicals for me.", fake)  # no outage named: the LLM picks the tools
        self.assertEqual([s["tool"] for s in r["steps"]], ["find_entity", "simulate"])
        self.assertEqual(r["steps"][1]["args"], {"supplier_id": "S11", "weeks": 6})
        self.assertEqual(r["method"], "agent")
        self.assertTrue(r["answer"].startswith(text))
        for s in SECTIONS:
            self.assertIn(s, r["answer"])
        self.assertEqual(r["scenario"], {"supplier_id": "S11", "weeks": 6.0})
        self.assertTrue(all("Baltic Compounds" in x for x in r["inferred_dependencies"]))
        tool_msgs = [m for m in fake.requests[1]["messages"] if m["role"] == "tool"]  # 2nd request sees the 1st result
        self.assertEqual(len(tool_msgs), 1)
        self.assertIn('"id":"S11"', tool_msgs[0]["content"])
        self.assertEqual([q["tool_choice"] for q in fake.requests], ["auto"] * 3)
        self.assertEqual({t["function"]["name"] for t in fake.requests[0]["tools"]}, set(chat.TOOLS))

    def test_stops_at_six_tool_calls(self):
        greedy = lambda messages, choice: calls(*[("find_entity", {"text": "Polyvest"})] * 4)  # noqa: E731
        answer = "Polyvest Petrochemicals is a Tier-2 supplier in Antwerp."
        fake = FakeLLM(greedy, greedy, answer, greedy)
        r = run_agent("Tell me everything about Polyvest", fake)
        self.assertEqual(len(r["steps"]), chat.AGENT_MAX_CALLS)  # 4 + 2 run, the other 2 refused
        self.assertEqual([q["tool_choice"] for q in fake.requests], ["auto", "auto", "none"])
        last = fake.requests[2]["messages"]
        tool_msgs = [m for m in last if m["role"] == "tool"]
        self.assertEqual(len(tool_msgs), 8)  # every tool call id gets an answer, as the API requires
        self.assertEqual(sum("limit" in m["content"] for m in tool_msgs), 2)
        self.assertTrue(r["answer"].startswith(answer))
        self.assertTrue(any("maximum of 6 tool calls" in a for a in r["assumptions"]))

    def test_unknown_id_is_an_error_the_loop_recovers_from(self):
        def llm(messages, choice):
            tool = [m for m in messages if m["role"] == "tool"]
            if not tool:
                return calls(("downstream", {"supplier_id": "S99"}))
            if len(tool) == 1:
                self.assertIn("Unknown supplier_id 'S99'", tool[0]["content"])
                return calls(("downstream", {"supplier_id": "S11"}))
            return final("Polyvest Petrochemicals feeds Werk Hamm and Werk Poznan.")
        r = run_agent("What depends on Polyvest?", FakeLLM(llm, llm, llm, llm))
        self.assertEqual([s["summary"].startswith("error") for s in r["steps"]], [True, False])
        self.assertTrue(r["answer"].startswith("Polyvest Petrochemicals feeds"))

    def test_inferred_links_are_always_named(self):
        text = "Polyvest Petrochemicals feeds both of our plants."
        fake = FakeLLM(calls(("downstream", {"supplier_id": "S11"})), text, text)
        r = run_agent("What depends on Polyvest?", fake)
        self.assertIn("Name these inferred (not verified) links", fake.requests[2]["messages"][-1]["content"])
        self.assertTrue(r["answer"].startswith(text + " Inferred, not verified: Polyvest Petrochemicals -> Baltic Compounds"))
        fake = FakeLLM(calls(("downstream", {"supplier_id": "S11"})), text + " The Baltic Compounds link is inferred.")
        r = run_agent("What depends on Polyvest?", fake)
        self.assertEqual(len(fake.requests), 2)  # no retry needed
        self.assertNotIn("Inferred, not verified:", r["answer"].split("\n\n")[0])

    def test_invented_number_is_rejected_after_one_retry(self):
        bad = "Without mitigation we lose €999,999 of margin."
        self.assertNotIn("999,999", json.dumps(chat.simulate("S11", 4)["data"]))  # really not a sim figure
        fake = FakeLLM(calls(("simulate", {"supplier_id": "S11", "weeks": 4})), bad, bad)
        r = run_agent("What if Polyvest stops for 4 weeks?", fake)
        self.assertEqual(len(fake.requests), 3)  # tool call, answer, one regeneration
        note = fake.requests[2]["messages"][-1]["content"]
        self.assertIn("Use only numbers from the tool results", note)
        self.assertNotIn("999,999", note)
        self.assertNotIn("999,999", r["answer"])
        self.assertNotIn("withheld", r["answer"])
        self.assertTrue(r["answer"].startswith(chat.NEUTRAL[False]))  # a neutral answer from the facts
        self.assertIn("€365,367", r["answer"].split("\n\n")[0])
        self.assertFalse(any("every number in it appears" in a for a in r["assumptions"]))

    def test_corrected_retry_is_kept(self):
        good = "Without mitigation we lose €365,367 of margin; with mitigation €39,725."
        fake = FakeLLM(calls(("simulate", {"supplier_id": "S11", "weeks": 4})), "We lose €987,654.", good)
        r = run_agent("What if Polyvest stops for 4 weeks?", fake)
        self.assertTrue(r["answer"].startswith("Polyvest Petrochemicals (S11, Tier-2, Antwerp, BE): " + good))

    def test_number_from_the_question_is_not_evidence(self):
        fake = FakeLLM("You would lose 123,456 m of pipe.", "You would lose 123,456 m of pipe.")
        r = run_agent("What if we lose 123,456 m of pipe?", fake)
        self.assertNotIn("123,456", r["answer"])

    def test_time_limit_answers_with_what_it_has(self):
        fake = FakeLLM("never asked")
        with mock.patch.object(chat, "AGENT_BUDGET_S", 0.0):
            r = run_agent("What if Polyvest stops for 4 weeks?", fake)
        self.assertEqual(fake.requests, [])
        self.assertIn("limit", r["answer"])
        self.assertEqual(r["method"], "agent")

    def test_agent_error_falls_back_to_rules(self):
        def down(*a, **k):
            raise ConnectionError("no network")
        r = run_agent("What if Polyvest Petrochemicals stops for 8 weeks?", down)
        self.assertEqual(r["method"], "rules")
        self.assertEqual(r["scenario"], {"supplier_id": "S11", "weeks": 8.0})
        self.assertTrue(any("agent was unavailable (ConnectionError)" in a for a in r["assumptions"]))


class OutOfScope(unittest.TestCase):
    QUESTIONS = ("Who is the CEO of Polyvest?", "Wer ist der Geschäftsführer von Polyvest Petrochemicals?",
                 "How many employees does Rhine Crackers have?")

    def test_people_questions_never_run_a_scenario_in_agent_mode(self):
        for q in self.QUESTIONS:
            with self.subTest(q):
                fake = FakeLLM(calls(("simulate", {"supplier_id": "S11", "weeks": 4})), "The CEO is Jane Doe.")
                r = run_agent(q, fake)
                self.assertTrue(r["answer"].startswith(OOS))
                self.assertIsNone(r["scenario"])
                self.assertEqual((fake.requests, r["steps"], r["method"]), ([], [], "agent"))

    def test_people_questions_never_run_a_scenario_in_rules_mode(self):
        for q in self.QUESTIONS:
            with self.subTest(q):
                r = chat.answer(q)
                self.assertTrue(r["answer"].startswith(OOS))
                self.assertIsNone(r["scenario"])
                self.assertEqual(r["method"], "rules")

    def test_a_disruption_with_people_words_is_still_a_scenario(self):
        r = chat.answer("What if the staff at Polyvest strike for 3 weeks?")
        self.assertEqual(r["scenario"], {"supplier_id": "S11", "weeks": 3.0})

    def test_a_supplier_name_without_disruption_gives_its_profile(self):
        for q in ("Tell me about Polyvest", "Welche unserer Werke hängen von Rhine Crackers ab?"):
            with self.subTest(q):
                r = chat.answer(q)
                self.assertIsNone(r["scenario"])
                self.assertIn("No outage was simulated", r["answer"])
                self.assertTrue(any("Werk Hamm" in f for f in r["verified_facts"]))

    def test_rules_answer_price_and_alternative_questions(self):
        r = chat.answer("What is the PE100 price trend?")
        self.assertTrue(any("+20%" in f and "illustrative" in f for f in r["verified_facts"]))
        r = chat.answer("Which alternatives exist for PP?")
        self.assertIn("Gulf Polymers Trading (S08)", r["verified_facts"][0])
        self.assertIsNone(r["scenario"])


class ResponseShape(unittest.TestCase):
    def test_old_fields_kept_and_new_fields_added_in_every_branch(self):
        q = "What if Polyvest stops?"
        out = {
            "rules scenario": chat.answer(q),
            "rules unknown": chat.answer("How is the weather in Paris?"),
            "rules profile": chat.answer("Tell me about Polyvest"),
            "rules out of scope": chat.answer("Who is the CEO of Polyvest?"),
            "agent": run_agent(q, FakeLLM(calls(("simulate", {"supplier_id": "S11"})), "Polyvest matters.")),
            "agent no tools": run_agent("Hello", FakeLLM("Our data does not contain greetings.")),
            "agent error": run_agent(q, mock.Mock(side_effect=TimeoutError())),
        }
        for name, r in out.items():
            with self.subTest(name):
                self.assertEqual(set(r), OLD_KEYS | NEW_KEYS)
                self.assertIsInstance(r["answer"], str)
                self.assertIn(r["method"], ("agent", "rules"))
                self.assertIsInstance(r["duration_s"], float)
                self.assertTrue(all(set(s) == {"tool", "args", "summary"} for s in r["steps"]))
        self.assertEqual(out["agent"]["steps"][0]["tool"], "simulate")
        self.assertTrue(any("4 weeks assumed" in a for a in out["agent"]["assumptions"]))  # weeks left out


class Tools(unittest.TestCase):
    def test_find_entity(self):
        ids = lambda t: [m["id"] for m in chat.find_entity(t)["data"]["matches"]]  # noqa: E731
        self.assertEqual(ids("Antwerp"), ["S11"])
        self.assertEqual(ids("PE100 110 mm pipe"), ["PE100-110"])
        self.assertEqual(ids("Belgium"), ["S05", "S11"])
        self.assertEqual(ids("Polyvesta Foods"), [])

    def test_downstream_and_upstream_mark_verified_and_inferred(self):
        d = chat.downstream("S11")["data"]
        self.assertEqual(d["plants"], ["Werk Hamm", "Werk Poznan"])
        self.assertEqual({x["status"] for x in d["links"]}, {"verified", "inferred"})
        u = chat.upstream("PE100-110")["data"]
        self.assertIn("Rhine Crackers (S16)", u["suppliers_by_tier"]["tier_3"])
        self.assertTrue(all(x["status"] in ("verified", "inferred") for x in u["links"]))

    def test_simulate_matches_the_dashboard(self):
        d = chat.simulate("S11", 4)["data"]
        no, mit = sim.simulate("S11", 4, mitigate=False), sim.simulate("S11", 4, mitigate=True)
        self.assertEqual(d["first_shortage_day_without_mitigation"]["Werk Hamm PE100 granulate"], no["first_shortage_day"]["P_HAM/M_PE100"])
        self.assertEqual(d["without_mitigation"]["lost_margin_eur"], no["total_lost_margin_eur"])
        self.assertEqual(d["with_mitigation"]["lost_margin_eur"], mit["total_lost_margin_eur"])
        self.assertEqual(d["with_mitigation"]["extra_purchase_cost_eur"], mit["mitigation_extra_cost_eur"])
        self.assertIn(f"€{no['total_lost_margin_eur']:,}", d["recommendation"])

    def test_single_points_of_failure_are_really_100_percent(self):
        rows = chat.single_points_of_failure()["data"]["single_points_of_failure"]
        self.assertTrue(rows)
        for (pl, m), sups in chat._spof().items():
            for s, _ in sups:
                lost = sum(p["share_lost"] for p in sim.simulate(s, 1, mitigate=False)["affected_paths"]
                           if (p["plant"], p["material"]) == (pl, m))
                self.assertGreaterEqual(lost, 0.999)

    def test_alternatives_ranked_with_upstream_risk(self):
        d = chat.alternatives("M_PE100", "S11")["data"]
        days = [a["ready_in_days"] for a in d["alternatives"]]
        self.assertEqual(days, sorted(days))
        self.assertTrue(all(a["supplier"] != "Polyvest Petrochemicals (S11)" for a in d["alternatives"]))

    def test_signals_label_their_source(self):
        def wx(lat, lon):
            return ("open-meteo", [{"alert": "ILLUSTRATIVE storm", "value": 110.0, "date": "2026-12-09", "source": "illustrative"}]
                    if (lat, lon) == chat.SITES["S11"] else [])
        with mock.patch.object(chat, "_site_weather", wx):
            d = chat.signals("M_PE100")["data"]
        self.assertEqual(d["prices"][0]["change_pct"], "+20%")
        self.assertIn("illustrative", d["prices"][0]["source"])
        self.assertEqual(d["weather_alerts"], [{"site": "Polyvest Petrochemicals (S11)", "alert": "ILLUSTRATIVE storm",
                                                "source": "illustrative"}])

    def test_bad_arguments_are_errors_not_exceptions(self):
        cases = [("simulate", '{"supplier_id": "S11", "weeks": 99}', "weeks must be"),
                 ("simulate", '{"supplier_id": "S11", "weeks": "6"}', "must be a number"),
                 ("downstream", '{"supplier_id": "P_HAM"}', "is a plant"),
                 ("downstream", "not json", "not valid JSON"),
                 ("downstream", '{"supplier": "S11"}', "Unknown argument"),
                 ("upstream", '{"product_or_material_id": "XYZ"}', "Unknown product_or_material_id"),
                 ("alternatives", '{"material_id": "gold"}', "Unknown material_id"),
                 ("teleport", "{}", "Unknown tool")]
        for name, raw, msg in cases:
            with self.subTest(name=name, raw=raw):
                _, r = chat.run_tool(name, raw)
                self.assertIn(msg, r["data"]["error"])
                self.assertTrue(r["summary"].startswith("error"))

    def test_results_are_compact(self):
        for name, args in [("find_entity", {"text": "pipe"}), ("downstream", {"supplier_id": "S16"}),
                           ("upstream", {"product_or_material_id": "P_HAM"}), ("single_points_of_failure", {})]:
            with self.subTest(name):
                data = chat.run_tool(name, args)[1]["data"]
                self.assertTrue(all(len(v) <= chat.MAX_ITEMS for v in data.values() if isinstance(v, list)))
                self.assertLess(len(json.dumps(data)), 12000)


if __name__ == "__main__":
    unittest.main()


class ProductQuestionsOffline(unittest.TestCase):
    def test_product_named_without_supplier_traces_its_suppliers(self):
        from backend import graph
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            for q in ("Which suppliers does PE100-110 depend on?", "What is PE100-110 made of?"):
                with self.subTest(q):
                    r = chat.answer(q)
                    self.assertFalse(r["answer"].startswith("Unknown"))
                    self.assertIsNone(r["scenario"])
                    names = {x["src_name"] for m in graph.trace("PE100-110")["materials"] for x in m["links"]}
                    self.assertTrue(all(n in "\n".join(r["all_facts"] + r["inferred_dependencies"]) for n in names))
            self.assertEqual(chat.answer("What if Polyvest stops for 4 weeks, how much PE100-110 do we lose?")["scenario"],
                             {"supplier_id": "S11", "weeks": 4.0})  # a named supplier with a disruption stays a scenario
