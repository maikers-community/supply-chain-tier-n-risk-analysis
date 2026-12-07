"""REST orchestration. Owner: C.  Run from the repo root: uvicorn backend.api:app --reload"""
import csv
import importlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import sim
from backend import chat, events, graph, mail_draft, news_feed

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DATA = sim.load()  # (suppliers, edges, inventory, products, bom, alternatives, materials), loaded once
SUPPLIERS, ALTS, MATS = DATA[0], DATA[5], DATA[6]
with open(os.path.join(D, "news_events.json")) as f:
    NEWS = {n["id"]: n for n in json.load(f)}
FEED = {n["id"]: n for n in news_feed.load_feed()}  # data/news_feed.json, synthetic
with open(os.path.join(D, "plants.csv")) as f:
    PLANTS = {r["id"]: r for r in csv.DictReader(f)}


def _name(node_id: str) -> str:
    """Human-readable name for user-facing text: "Werk Hamm", "Gulf Polymers Trading (S08)", "PE100 granulate"."""
    if node_id in SUPPLIERS:
        return f"{SUPPLIERS[node_id]['name']} ({node_id})"
    return (PLANTS.get(node_id) or MATS.get(node_id) or {}).get("name", node_id)

ASSUMPTIONS = [
    "All companies, plants and numbers are synthetic (gen_data.py).",
    "A supplier's share is our dependency on it: losing a supplier of 40% of a material loses 40% of it.",
    "A plant feels the outage only after the transport time plus the stock each supplier holds on the way.",
    "Alternative suppliers have only limited spare capacity (industry-wide shortage).",
    "A new PE100 or PP supplier must be approved (qualified) first, which takes time.",
    "Material lost during the outage is not made up afterwards.",
]

MAX_WEEKS = 52  # longest outage the sim runs: /analyze and /simulate reject more, an extracted duration is capped
EXT_POOL = ThreadPoolExecutor(8)  # optional sources (A's weather.py, prices.py): may be missing, fail or hang
EXT_TIMEOUT = 4.0  # seconds for all optional sources together

app = FastAPI(title="Tier-N Supply Chain Risk (synthetic data)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class AnalyzeReq(BaseModel):
    news_id: str | None = None
    feed_id: str | None = None
    text: str | None = None
    weeks: float | None = None


class SimulateReq(BaseModel):
    supplier_id: str
    weeks: float = 4
    mitigate: bool = True


class ChatReq(BaseModel):
    question: str


def alternatives(disrupted: str, materials: set[str], hit_nodes: set[str]) -> list[dict]:
    """Ranked by ready_in_days, then price. upstream_risk: the alternative is itself downstream
    of the disrupted supplier in the graph (so its spare capacity may not be real)."""
    rows = []
    for a in ALTS:
        if a["supplier"] == disrupted or a["material"] not in materials:
            continue
        lead = int(a["lead_days"])
        qual = int(a["qualification_days"]) if MATS[a["material"]]["qualification_required"] == "1" else 0
        rows.append({"supplier_id": a["supplier"], "name": SUPPLIERS[a["supplier"]]["name"], "material": a["material"],
                     "spare_t_per_month": float(a["spare_t_per_month"]), "price_eur_t": float(a["price_eur_t"]),
                     "lead_days": lead, "qualification_days": qual, "ready_in_days": lead + qual,
                     "needs_qualification": qual > 0, "upstream_risk": a["supplier"] in hit_nodes})
    rows.sort(key=lambda r: (r["ready_in_days"], r["price_eur_t"]))
    return [dict(r, rank=i + 1) for i, r in enumerate(rows)]


def _days(d: dict) -> str:
    """{"P_HAM/M_PE100": 26, ...} -> "Werk Hamm PE100 granulate from day 26, ..." (earliest first)."""
    return ", ".join(" ".join(map(_name, k.split("/"))) + f" from day {v}"
                     for k, v in sorted(d.items(), key=lambda kv: (kv[1], kv[0])))


def _flags(a: list[dict]) -> str:
    return (" (needs qualification)" if any(x["needs_qualification"] for x in a) else "") + \
           (" (upstream risk: fed by the disrupted supplier)" if any(x["upstream_risk"] for x in a) else "")


def _orders(mit: dict, alts: list[dict], late_after: float | None = None) -> str:
    """The sim's spot purchases, one entry per supplier, earliest ready first. With late_after (days): suppliers
    ready only later are named in one short tail, without tons, as long as at least one supplier is ready in time."""
    alt = {(a["supplier_id"], a["material"]): a for a in alts}
    orders = {}  # supplier -> [(material, t, alternative row)]
    for key, t in sorted(mit["mitigation_volumes_t"].items()):  # sim builds the dict from a set: fix the order
        m, s = key.split("<-")
        if t > 0:
            orders.setdefault(s, []).append((m, t, alt.get((s, m), {})))
    ready = lambda items: max((x["ready_in_days"] for _, _, x in items if x), default=10**6)  # noqa: E731
    ranked = sorted(orders.items(), key=lambda kv: (ready(kv[1]), -sum(t for _, t, _ in kv[1])))
    late = [(s, items) for s, items in ranked if late_after is not None and ready(items) > late_after]
    if len(late) == len(ranked):  # nobody in time: keep the full detail
        late = []
    parts = []
    for s, items in ranked[:len(ranked) - len(late)]:
        a = [x for _, _, x in items if x]
        tons = " + ".join(f"{t:,} t {MATS[m]['name'].split()[0]}" for m, t, _ in items)
        when = f", ready in {max(x['ready_in_days'] for x in a)} days" if a else ""
        parts.append(f"{_name(s)}: {tons}{when}{_flags(a)}")
    if late:
        a = [x for _, items in late for _, _, x in items if x]
        parts.append("later, ready only after the outage: " + ", ".join(_name(s) for s, _ in late) + _flags(a))
    return "; ".join(parts)


def recommendation(no_mit: dict, mit: dict, alts: list[dict]) -> str:
    """Short mitigation advice, no LLM: every figure is copied from the sim results or the alternatives table."""
    buy, cost = mit["mitigation_volumes_t"], mit["mitigation_extra_cost_eur"]
    if not no_mit["total_lost_meters"]:
        breach = no_mit["first_safety_stock_breach_day"]
        if not breach:
            return "No production loss and no safety-stock breach expected: no extra order needed, keep monitoring."
        if not buy:
            return (f"No production loss expected, but safety stock is breached ({_days(breach)}) and no alternative "
                    "supplier is in the data: watch stock levels.")
        return (f"No production loss expected, but safety stock is breached ({_days(breach)}). To keep the buffer, "
                f"order from {_orders(mit, alts)}, for €{cost:,} extra purchasing cost.")
    if not buy:
        return (f"No alternative supplier can deliver in time: expect a lost margin of "
                f"€{no_mit['total_lost_margin_eur']:,}; consider customer allocation.")
    saved = no_mit["total_lost_margin_eur"] - mit["total_lost_margin_eur"]
    rest = "remaining shortage: " + _days(mit["first_shortage_day"]) if mit["first_shortage_day"] else "no remaining shortage"
    return (f"Order from {_orders(mit, alts, mit['weeks'] * 7)}. This cuts the lost margin from €{no_mit['total_lost_margin_eur']:,} "
            f"to €{mit['total_lost_margin_eur']:,} (€{saved:,} avoided) for €{cost:,} extra purchasing cost; {rest}.")


def _optional(module: str, fn: str):
    try:
        return getattr(importlib.import_module(f"backend.{module}"), fn)
    except Exception:  # not written yet or broken at import: the field stays []
        return None


def _result(f, deadline: float) -> list[dict]:
    """The dict items of an optional source's future, or [] if it raised, returned junk or missed the deadline."""
    try:
        return [x for x in f.result(timeout=max(0.0, deadline - time.monotonic())) or [] if isinstance(x, dict)]
    except Exception:
        return []


def extras(g: dict, materials: set[str]) -> tuple[list, list, list]:
    """weather alerts for affected suppliers and plants, price alerts for affected materials, World Bank cost drivers of
    affected materials. [] for any source that is missing, raises, returns junk or is slower than EXT_TIMEOUT:
    they can never break /analyze."""
    site_alerts, price_alerts = _optional("weather", "site_alerts"), _optional("prices", "price_alerts")
    market_indicators = _optional("prices", "market_indicators")
    sites = [n for n in g["nodes"] if n["type"] in ("supplier", "plant") and n["affected"] and n["lat"] is not None]
    wf = [(n, EXT_POOL.submit(site_alerts, n["lat"], n["lon"])) for n in sites] if site_alerts else []
    pf = EXT_POOL.submit(price_alerts) if price_alerts else None
    mf = EXT_POOL.submit(market_indicators) if market_indicators else None
    deadline = time.monotonic() + EXT_TIMEOUT
    result = lambda f: _result(f, deadline)  # noqa: E731
    weather = [{**a, "supplier_id": n["id"], "name": n["name"]} for n, f in wf for a in result(f)]
    prices = [p for p in result(pf) if p.get("material") in materials] if pf else []
    market = [m for m in result(mf) if materials & set(m.get("drives") or [])] if mf else []
    return weather, prices, market


def analyze(news_id: str | None = None, text: str | None = None, weeks: float | None = None,
            feed_id: str | None = None) -> dict:
    if text is None and feed_id:
        text = news_feed.text(FEED[feed_id])  # the endpoint checks feed_id first (404)
    if text is None:
        n = NEWS[news_id]  # the endpoint checks news_id first (404)
        text = f"{n['headline']}. {n['body']}"
    try:
        ev = events.extract_event(text)
    except Exception:  # LLM down or malformed answer: the demo must keep working
        ev = events.keyword_event(text)
    out = {"event": ev, "graph": None, "sim_no_mitigation": None, "sim_mitigated": None,
           "alternatives": [], "emails": [], "assumptions": ASSUMPTIONS, "scenario_table": None, "sensitivity": None,
           "weather": [], "prices": [], "market": [], "recommendation": None}
    sid = ev["company_id"]
    if not ev["relevant"] or sid not in SUPPLIERS:
        return out
    w = weeks if weeks is not None else ev["weeks"]
    capped = []
    if not w <= MAX_WEEKS:  # an extracted duration ("2000 weeks") is never checked by the endpoint; also NaN
        capped = [f"Outage of {w:g} weeks capped at {MAX_WEEKS} weeks for the simulation."]
        ev = dict(ev, weeks=float(MAX_WEEKS), rationale=f"{ev['rationale']} {capped[0]}")
        w = float(MAX_WEEKS)
    no_mit = sim.simulate(sid, w, mitigate=False, data=DATA)
    g = graph.get_graph([sid], materials=True)  # material nodes: trace a product back to its materials
    hit_nodes = {n["id"] for n in g["nodes"] if n["affected"]}
    mats = {p["material"] for p in no_mit["affected_paths"]} or set(ev["materials"])
    alts = alternatives(sid, mats, hit_nodes)
    top = {}  # one e-mail per supplier: top 3 suppliers without upstream risk, all their materials in rank order
    for a in alts:
        if not a["upstream_risk"] and (a["supplier_id"] in top or len(top) < 3):
            top.setdefault(a["supplier_id"], []).append(a["material"])
    with ThreadPoolExecutor(3) as pool:  # mail_draft may call an LLM: draft the e-mails in parallel
        drafts = pool.map(lambda s: mail_draft.draft_email(s, ",".join(top[s]), w, {"event": ev}), top)
        emails = [{"supplier_id": s, "material": top[s][0], "materials": top[s], **d} for s, d in zip(top, drafts)]
    weather, prices, market = extras(g, mats)
    inferred = [f"Inferred (unverified) link used: {_name(e['src'])} -> {_name(e['dst'])}, {_name(e['material'])}, "
                f"share {e['share']:.0%} ({e.get('evidence', 'no evidence')})"
                for e in g["edges"] if e["affected"] and not e["verified"]]
    mit = sim.simulate(sid, w, mitigate=True, data=DATA)
    out.update(event=ev, graph=g, sim_no_mitigation=no_mit, sim_mitigated=mit, recommendation=recommendation(no_mit, mit, alts),
               alternatives=alts, emails=emails, assumptions=ASSUMPTIONS + capped + inferred,
               scenario_table=sim.scenario_table(sid, DATA), sensitivity=sim.sensitivity(sid, w, DATA),
               weather=weather, prices=prices, market=market)
    return out


def check_weeks(weeks: float | None):
    """0 < weeks <= 52: the sim gives nonsense for <= 0 (negative horizon) and NaN crashes it."""
    if weeks is not None and not 0 < weeks <= MAX_WEEKS:  # also false for NaN
        raise HTTPException(422, f"weeks must be > 0 and <= {MAX_WEEKS}, got {weeks}")


@app.get("/health")
def health():
    return {"status": "ok", "openai_key": bool(os.getenv("OPENAI_API_KEY")), "neo4j_uri": bool(os.getenv("NEO4J_URI"))}


@app.get("/news")
def news():
    return [{k: v for k, v in n.items() if k != "expected"} for n in NEWS.values()]


_feed_cache: dict[str, list] = {}  # "llm" | "keyword" -> scan_feed() rows, once per server start and mode
_feed_lock = threading.Lock()


@app.get("/feed")
def feed():
    """news_feed.scan_feed(): every item of data/news_feed.json through event extraction, relevant first.
    Scanned once per mode (with/without OPENAI_API_KEY) and kept in memory: a dashboard refresh costs no LLM calls."""
    mode = "llm" if os.getenv("OPENAI_API_KEY") else "keyword"
    with _feed_lock:  # concurrent first requests scan once
        if mode not in _feed_cache:
            _feed_cache[mode] = news_feed.scan_feed()
        return _feed_cache[mode]


@app.post("/analyze")
def analyze_endpoint(req: AnalyzeReq):
    """Input precedence: non-blank text, then feed_id, then news_id."""
    text = (req.text or "").strip() or None  # blank text counts as no text
    if not req.news_id and not req.feed_id and not text:
        raise HTTPException(422, "give news_id, feed_id or a non-empty text")
    if not text and req.feed_id and req.feed_id not in FEED:
        raise HTTPException(404, f"unknown feed_id {req.feed_id}")
    if not text and not req.feed_id and req.news_id not in NEWS:
        raise HTTPException(404, f"unknown news_id {req.news_id}")
    check_weeks(req.weeks)
    try:
        return analyze(req.news_id, text, req.weeks, None if text else req.feed_id)
    except Exception as e:  # a bug, not bad input: say what broke instead of a misleading 404
        raise HTTPException(500, f"analyze failed: {type(e).__name__}: {e}") from e


@app.post("/simulate")
def simulate_endpoint(req: SimulateReq):
    if req.supplier_id not in SUPPLIERS:
        raise HTTPException(404, f"unknown supplier_id {req.supplier_id}")
    check_weeks(req.weeks)
    return sim.simulate(req.supplier_id, req.weeks, req.mitigate, data=DATA)


@app.post("/chat")
def chat_endpoint(req: ChatReq):
    return chat.answer(req.question)


@app.get("/graph")
def graph_endpoint(disrupted: str = "", materials: bool = False):
    return graph.get_graph([s for s in disrupted.split(",") if s], materials=materials)


@app.get("/signals")
def signals_endpoint():
    """Watchlist without any news event: weather alerts at every supplier and plant site, every World Bank cost
    driver; each item + products = ids of our products it can hit. A part is [] if its module is missing, raises
    or is slower than EXT_TIMEOUT."""
    site_alerts, market_indicators = _optional("weather", "site_alerts"), _optional("prices", "market_indicators")
    sites = [(i, r) for i, r in list(SUPPLIERS.items()) + list(PLANTS.items()) if r.get("lat") and r.get("lon")]
    wf = [(i, r, EXT_POOL.submit(site_alerts, float(r["lat"]), float(r["lon"]))) for i, r in sites] if site_alerts else []
    mf = EXT_POOL.submit(market_indicators) if market_indicators else None
    deadline = time.monotonic() + EXT_TIMEOUT
    products = DATA[3]

    def hit_by(site: str) -> list[str]:
        if site in PLANTS:
            return [p["id"] for p in products if p["plant"] == site]
        return [n["id"] for n in graph.get_graph([site])["nodes"] if n["type"] == "product" and n["affected"]]
    weather = []
    for i, r, f in wf:
        alerts = [a for a in _result(f, deadline) if a.get("alert")]
        if alerts:
            tier = int(r["tier"]) if r.get("tier") else None
            kind = "supplier" if i in SUPPLIERS else "plant"
            weather += [{**a, "site_id": i, "name": r["name"], "type": kind, "tier": tier, "products": hit_by(i)}
                        for a in alerts]
    market = [{**m, "products": [p["id"] for p in products if set(graph.BOM[p["id"]]) & set(m.get("drives") or [])]}
              for m in (_result(mf, deadline) if mf else [])]
    return {"weather": weather, "market": market}


@app.get("/trace")
def trace_endpoint(product: str):
    try:
        return graph.trace(product)
    except KeyError:
        raise HTTPException(404, f"unknown product {product}") from None
