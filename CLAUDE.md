# Tier-N Supply Chain Risk Intelligence (Hackathon, 7 Dec 2026)
Read PLAN.md first. This file is the shared contract. Keep it short; do not add features beyond it.

## Goal
News event → LLM extracts company → Neo4j graph traces Tier-3→Tier-1→plant→product → sim.py computes stock/production/€ impact (2/4/8 weeks, with/without mitigation) → alternatives + draft supplier e-mails → interactive dashboard. Distinguish **verified vs inferred** dependencies, state **assumptions**.

## Layout / ownership (one owner per file, avoid edit conflicts)
- `data/`, `gen_data.py`, `sim.py`, `load_neo4j.py`: exist and work. Only C edits `sim.py`.
- `backend/api.py` (FastAPI, orchestration): **C**
- `backend/graph.py` (Neo4j queries; falls back to CSV if no Neo4j): **B**
- `backend/events.py`, `backend/chat.py`, `backend/mail_draft.py` (OpenAI): **A**
- `app/app.py` (Streamlit dashboard): **D**

## Function contracts (stubs already return mock data; replace the body, keep the signature + return shape)
- `events.extract_event(text:str)->dict`: `{"relevant":bool,"company_id":str|None,"company_name":str,"location":str|None,"materials":[str],"weeks":float,"confidence":float,"rationale":str}` (relevant=False for strike/snow/unrelated news). `events.keyword_event(text)` = no-LLM fallback, same shape: keep it.
- `graph.get_graph(disrupted:list[str])->dict`: `{"nodes":[{"id","name","type":"supplier|plant|product|material","tier":int|None,"lat","lon","affected":bool}],"edges":[{"src","dst","material","share","verified":bool,"affected":bool}]}`
- `sim.simulate(supplier_id,weeks,mitigate=True)->dict`: see sim.py docstring (already implemented). Adds `stock_t_by_day: {"P_x/M_y": [float]}` (affected plant/material pairs, day 0..horizon) for the runway chart (C).
- `mail_draft.draft_email(supplier_id:str,material_id:str,weeks:float,context:dict)->{"subject":str,"body":str}`
- `chat.answer(question:str)->{"answer":str,"evidence":[str]}` (grounded in graph/sim results; say "unknown" if not in data)
- REST (C): `POST /analyze {news_id|feed_id|text, weeks?}` → `{event, graph, sim_no_mitigation, sim_mitigated, alternatives, emails, assumptions, ...}` (full shape in CONTRACT below); `POST /simulate {supplier_id,weeks,mitigate}`; `POST /chat {question}`; `GET /graph?disrupted=S11`; `GET /trace?product=PE100-110`; `GET /signals`; `GET /health`; `GET /news`; `GET /feed`
- `/analyze` lists: `alternatives[]` = `{supplier_id,name,material,spare_t_per_month,price_eur_t,lead_days,qualification_days,ready_in_days,needs_qualification,upstream_risk,rank}` sorted by ready_in_days then price (`upstream_risk` = the alternative is itself downstream of the disrupted supplier); `emails[]` = `{supplier_id,material,materials,subject,body}`, one per supplier for the top 3 suppliers without upstream_risk, listing all their materials; `assumptions[]` = str (fixed list + one line per inferred edge used). If `event.relevant` is false: `graph`/`sim_*` = null, lists empty.

## CONTRACT (owner C; the exact reference for `/analyze` and `/chat`, it supersedes the one-liners above)
`POST /analyze {"news_id":"N1"} | {"feed_id":"F01"} | {"text":str}, "weeks"?: float` → JSON object. Precedence: non-blank text, then feed_id
(text of that `data/news_feed.json` item: "headline. body"), then news_id. Example values are the real N1 response (4 weeks), except where marked *(illustrative)*.
Fields marked **[optional]** are not served yet: the dashboard must handle them missing (`r.get(...)`). Never rename or remove a field without a CONTRACT commit.
```
event: {                                   # always present
  relevant: bool = true                    # false -> graph, sim_* = null; lists = []; optional fields null/[]
  company_id: str|null = "S11"   company_name: str = "Polyvest Petrochemicals"
  location: str|null = "Antwerp"           # site named in the text (LLM), else the supplier's city (suppliers.csv); null if not relevant
  materials: [str] = ["M_PE100","M_PP"]    # those the text names (else all the supplier delivers); the sim still stops the whole site
  weeks: float = 4.0 (0.0 if not relevant; an extracted duration over 52 is capped to 52, said in rationale + assumptions)
  confidence: float = 0.5        rationale: str = "Keyword match (no LLM): supplier 'Polyvest Petrochemicals', ..."}
graph: {nodes: [ {id: str = "S01", name: str = "Rhein Polymer Handel", type: "supplier"|"plant"|"material"|"product",
                  tier: int|null = 1 (null for plant/material/product), lat: float|null = 50.94,
                  lon: float|null = 6.96 (null for material/product), affected: bool = true,
                  category: str = "polymer" (material nodes only: polymer|additive|filler|component|raw, materials.csv)} ],
                  # N1: 32 nodes (16 supplier, 2 plant, 7 material, 7 product); material affected = short at a plant using it
        edges: [ {src: str = "S11", dst: str = "S02", material: str = "M_PE100",
                  share: float|null = 0.4 (null on plant->product and material->product),
                  verified: bool = false, affected: bool = true, evidence: str = "inferred: customs/shipping data"} ],
                  # N1: 64 edges = 41 supply + plant->product, and 23 material->product (one per BOM line, "bill of materials")
        source: "neo4j"|"csv" = "neo4j"}   # where the impact trace ran; identical result either way (tests/test_graph.py)
        # /analyze calls get_graph(ids, materials=True); GET /graph adds material nodes only with ?materials=true
sim_no_mitigation, sim_mitigated: {        # identical keys; straight from sim.simulate(company_id, weeks, mitigate)
  disrupted: [str] = ["S11"]   weeks: float = 4.0   mitigation: bool = false | true
  affected_paths: [ {plant: str = "P_HAM", material: str = "M_PE100", via: str = "S01" (Tier-1 supplier),
                     share_lost: float = 0.595, onset_day: int = 14,
                     chain: [str] = ["S11","S01","P_HAM"]  Tier-N -> plant, the chain carrying the largest share,
                     verified: bool = true                 false if any link on any chain feeding this path is inferred} ]
  inventory_coverage_days: {"P_HAM/M_PE100": float = 8.0, ...}            # full-coverage days, affected pairs only
  first_shortage_day: {"P_HAM/M_PE100": int = 26, ...}                    # mitigated: {"P_HAM/M_PE100": 38}; missing key = no shortage
  first_safety_stock_breach_day: {"P_HAM/M_PE100": int = 18, ...}
  stock_t_by_day: {"P_HAM/M_PE100": [float] = [382.9, 382.9, ...]}       day 0..weeks*7+60, same keys as coverage (runway chart);
                                                                          # supply is lost on days [onset, onset + weeks*7)
  inferred_links_used: [str] = ["S11->S02 M_PE100", "S11->S02 M_PP"]      # inferred edges that carry loss in this scenario
  affected_products: [ {product: str = "PE100-110", plant: str = "P_HAM", lost_meters: int = 88625,
                        lost_margin_eur: int = 186112, lost_revenue_eur: int = 815350} ]   # sorted by lost margin, desc
  total_lost_meters: int = 165181 (mitigated 14941)   total_lost_margin_eur: int = 365367 (39725)
  total_lost_revenue_eur: int = 1655036 (180522)      mitigation_extra_cost_eur: int = 0 (62754)
  mitigation_volumes_t: {"M_PE100<-S08": int = 297, ...}                  # {} without mitigation
}
alternatives: [ {supplier_id: str = "S08", name: str = "Gulf Polymers Trading", material: str = "M_PP",
                 spare_t_per_month: float = 200.0, price_eur_t: float = 1150.0, lead_days: int = 9, qualification_days: int = 0,
                 ready_in_days: int = 9, needs_qualification: bool = false, upstream_risk: bool = false, rank: int = 1} ]  # 8 rows
emails: [ {supplier_id: str = "S08", material: str = "M_PP" (first of materials), materials: [str] = ["M_PP","M_PE100"],
           subject: str = "RFQ: PP copolymer granulate, ...", body: str} ]
         # one draft per supplier (N1: S08, S09, S22): top 3 suppliers without upstream_risk, all their alternatives' materials
         # in rank order; draft_email(supplier_id, "M_PP,M_PE100", ...) gets them comma separated. Drafts only, never sent
assumptions: [str] = ["All companies, plants and numbers are synthetic (gen_data.py).", ...,
                      "Inferred (unverified) link used: Polyvest Petrochemicals (S11) -> Baltic Compounds (S02), PE100 granulate,
                      share 40% (inferred: customs/shipping data)"]
              # user-facing texts (assumptions, recommendation) name plants and materials, suppliers as "Name (S08)"; ids stay in the JSON fields
scenario_table: [ {weeks: float = 4, mitigation: bool = false, total_lost_meters: int = 165181, total_lost_margin_eur: int = 365367,
                   total_lost_revenue_eur: int = 1655036, mitigation_extra_cost_eur: int = 0,
                   first_shortage_day: {"P_HAM/M_PE100": 26, ...}} ]    # 6 rows: weeks 2/4/8 x mitigation false/true; null if not relevant
sensitivity: {weeks: float = 4.0, mitigation: false, with_inferred_meters: int = 165181, verified_only_meters: int = 105152,
              delta_meters: int = 60029, with_inferred_margin_eur: int = 365367, verified_only_margin_eur: int = 279581,
              delta_margin_eur: int = 85786, inferred_edges: [str] = ["S11->S02 M_PE100", "S11->S02 M_PP"]}
              # loss (no mitigation) if inferred links are real vs. only verified links exist; null if not relevant
weather: [ {supplier_id: str, name: str, alert: str, value: float, date: str, source: "open-meteo"|"offline"|"illustrative"} ]   always present: affected suppliers and plants only
         (supplier_id holds the site id, e.g. "S11" or "P_HAM"); [] if
         no module yet/none/error/offline/>4 s; item = a weather.site_alerts item + supplier_id, name. *(illustrative: {"S11","Polyvest Petrochemicals","heavy snow",25.0,"2026-12-09"})*
prices:  [ {material: str, price_eur_t: float, change_pct: float, alert: str} ]   always present: affected materials only; [] if no module yet/none/error/offline/>4 s
         *(illustrative: {"M_PE100", 1265.0, 5.4, "PE100 +5.4% in 4 weeks"})*
market:  [ {commodity: str = "Crude oil, Brent", unit: str = "$/bbl", month: str = "2026-11", price: float = 95.3,
            change_3m_pct: float|null = 4.8, change_12m_pct: float|null = 49.8, alert: str = "Crude oil, Brent +49.8% in 12 months",
            drives: [str] = ["M_NAPH","M_ETH","M_PE100","M_PP"], why: str, source: str = "World Bank Commodity Price Data (Pink Sheet), monthly"} ]
         # always present: REAL World Bank prices of the cost drivers of affected materials (drives ∩ affected); alert if
         # |3 m| >= 10 % or |12 m| >= 20 %, else ""; [] if not relevant/none/error/>4 s. Snapshot data/worldbank_prices.csv
recommendation: str|null = "Order from Gulf Polymers Trading (S08): 297 t PE100 + 195 t PP, ready in 9 days; Iberia Resins (S09):
                233 t PE100 + 52 t PP, ready in 10 days. This cuts the lost margin from €365,367 to €39,725 (€325,642 avoided)
                for €62,754 extra purchasing cost; remaining shortage: Werk Hamm PE100 granulate from day 38."
                # no LLM: tons = sim_mitigated.mitigation_volumes_t, days = alternatives.ready_in_days, € = sim totals;
                # suppliers by ready day; flags "(needs qualification)" / "(upstream risk ...)"; null if not relevant.
                # suppliers ready only after the outage (ready_in_days > weeks*7) are named in one tail without tons:
                # "; later, ready only after the outage: Adria Polyolefins (S22), ... (needs qualification)" (all in full if none is in time)
                # No production loss: "No production loss and no safety-stock breach expected ..." or, if safety stock
                # is breached, the top-up order and its cost (or "watch stock levels" when no alternative exists)
```
Sources of the optional fields (A): `weather.site_alerts(lat:float, lon:float)->[{"alert":str,"value":float,"date":str}]`,
called per affected supplier and plant (C adds supplier_id = the site id, name); `prices.price_alerts()->[{"material","price_eur_t","change_pct","alert"}]`, `prices.market_indicators()->[market item]`
(refresh the snapshot: `python3 -m backend.prices`). C calls them only if the module exists, in a thread pool with try/except and a 4 s budget: they can never break `/analyze`.
Errors: unknown `news_id` or `feed_id` → 404; none of `news_id`, `feed_id`, non-blank `text` → 422; `weeks` not in (0, 52] (or NaN) → 422 (also `/simulate`); any other failure in `/analyze` → 500 `"analyze failed: <Exception>: <msg>"`. `POST /simulate` unknown `supplier_id` → 404.

`GET /feed` → `news_feed.scan_feed()` (A): every item of `data/news_feed.json` (12, synthetic) through `events.extract_event`, plus with `NEWS_LIVE=1`
up to 10 live Google News RSS items (id "L" + 6 hex, extra fields `source`, `url`; none offline or after 4 s),
relevant first, then confidence desc, then date desc. Scanned once per server start and mode (LLM if `OPENAI_API_KEY`, else keyword),
then served from memory (no LLM calls on refresh). Item: `{id: "F01", date: "2026-12-07", headline: str, relevant: bool,
supplier_id: str|null = "S16", material: str|null = "M_PE100,M_PP" (comma-separated), weeks: float = 6.0, confidence: float,
method: "llm"|"keyword", rationale: str}`. Analyse one with `POST /analyze {"feed_id": "F01"}`. `GET /news` is unchanged: the 4
demo items of `data/news_events.json` `{id, date, source, headline, body}` for the dashboard's news list.

`GET /signals` → watchlist without any news event (C): `{weather: [weather.site_alerts item + site_id, name, type: "supplier"|"plant",
tier: int|null, products: [str]], market: [prices.market_indicators item + products: [str]]}`; weather = alert items at EVERY supplier
and plant site, market = every World Bank series; `products` = ids of our products the site or series can hit (supplier: downstream
products as in get_graph; plant: products made there; market: BOM contains a `drives` material). A part is [] if its module is
missing, fails or takes > 4 s.

`GET /trace?product=PE100-110` → `graph.trace(product_id)` (B), unknown product → 404: `{product, name, plant, plant_name,
materials: [{material, name, category, kg_per_m (bom.csv), links: [{src, src_name, tier, dst, dst_name, material, material_name,
share, verified, evidence, depth}]}]}`: every supplier chain behind each material, depth-first, depth 1 = delivers to the plant
(same input rule as sim.py: links of the same material, else the node's raw-material inputs).

`POST /chat {"question": str}` → `{"answer": str, "evidence": [str]}` = `chat.answer(question:str)` (A). Answer only from graph/sim/CSV
results; anything else → say "unknown". `evidence` = where each figure came from, e.g. `["sim.simulate('S11', 4, mitigate=False)",
"PE100-110 @ P_HAM: 88,625 m lost"]`. Never raises: on LLM error/timeout return a grounded template answer.

## Rules
- Python 3.11+, no extra frameworks beyond requirements.txt. Secrets only via env (`.env`, never commit): `OPENAI_API_KEY`, `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`.
- All data is synthetic/fictional; say so in the UI. Never invent numbers: every figure shown must come from `sim.simulate` or the CSVs.
- Never call real suppliers/e-mail: drafts only.
- Commit small, `git pull --rebase` before push, touch only your own files. If you need a contract change, edit this file in a separate commit and tell the team.
- Done = works offline on `data/news_events.json` N1; demo script in PLAN.md runs end to end.

## Code
- Minimal and correct: smallest code that meets the contract, run it before you push.
- Load data once; external calls (LLM, Neo4j, web) have a timeout and an offline fallback.
- English only.
