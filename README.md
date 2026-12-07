# Tier-N Supply Chain Risk Intelligence

A pipe manufacturer sees its Tier-1 suppliers, but disruptions start two or three tiers further up and arrive weeks
later as an empty silo. This tool reads a news item, recognises the disrupted company, traces it through a multi-tier
supply graph to our plants and products, and simulates day by day when stock runs out and how much production, revenue
and margin is lost over 2, 4 or 8 weeks, with and without mitigation. It then ranks alternative suppliers, recommends an
order (who, how many tons, ready when, what it costs, what it saves) and drafts the RFQ e-mails. In the demo case (N1,
a 4-week outage at a Tier-2 polymer producer) the first shortage hits on **day 26** and mitigation cuts the lost margin
from **€365,367 to €39,725** for €62,754 of extra spot buying. Every figure comes from a deterministic simulation; the
LLM only reads and writes text.

> **All companies, plants and figures are synthetic** (`gen_data.py`). E-mails are drafts only, never sent.

## Architecture
```
news text ──▶ event extraction ──▶ supply graph ──▶ simulation ──▶ alternatives ──▶ recommendation ──▶ dashboard
              backend/events.py    backend/graph.py   sim.py        backend/api.py   + RFQ e-mails     app/app.py
              LLM (JSON mode) or   Cypher on Neo4j,   day-by-day    ranked by ready  backend/api.py,   Streamlit
              keyword fallback     same rule on CSV   stock + €     day, then price  mail_draft.py
```
| Step | What happens |
|---|---|
| Event extraction | `{relevant, company, materials, weeks, confidence, rationale}`. Short or unrelated news (one-day strike, snow warning, a company outside our network) is filtered as a false alarm, with the reason shown. |
| Graph | 21 suppliers (Tier 1–3), 2 plants, 7 products and the 7 materials in their bill of materials; 34 supply links. A product can be traced back to its materials and suppliers. The impact trace runs as Cypher on Neo4j, or on the CSVs when Neo4j is absent or slow; both give the identical graph (`tests/test_graph.py`). |
| Simulation | For each plant/material pair: when the loss reaches the plant (lead time + buffer at each tier), stock coverage, first safety-stock breach, first shortage, lost metres per product, lost revenue and margin; with mitigation, spot purchases from alternatives within their spare capacity, lead time and qualification time. |
| Alternatives | Every supplier that can deliver the affected materials, ranked by `ready_in_days` (lead + qualification), then price; `upstream_risk` flags an alternative that itself depends on the disrupted company. |
| Recommendation + e-mails | One sentence built from the sim and the alternatives table only (no LLM, no invented numbers); one RFQ draft per supplier for the top 3 suppliers without upstream risk. |
| Dashboard | One screen, top to bottom: an event bar (red DISRUPTION or grey NO IMPACT), outage cards for 2, 4 and 8 weeks (plus the news item's own length) with lost profit "no action → with action", three answers (when we run out, what we lose, what to do, with the supplier e-mails one click away), the stock runway per plant and material with a No action / With action toggle, and the affected supply chain (the full network, and a map where hovering a site shows what the event does there, behind "Show full network"). The figures behind them sit in a collapsed "Details"; tabs: Alternatives & e-mails (drafts with Copy), Trace a product (a tree, ✓ confirmed / ? not confirmed), Signals (weather, prices, risk feed), Assumptions & sources (sensitivity) and Ask a question (grounded Q&A). The sidebar picks demo news, a risk-feed item or pasted text. |

The REST contract (`POST /analyze` with `news_id`, `feed_id` or `text`, `/simulate`, `/chat`, `GET /graph`, `/news`, `/feed`, `/health`) is in `CLAUDE.md`.

## Why the numbers can be trusted
- **VERIFIED vs INFERRED links.** Each supply link carries its evidence: 31 are verified (contract, supplier declaration,
  public report), 3 are inferred (customs/shipping data, trade press). Inferred links are drawn dashed, and every inferred
  link that carries loss in a scenario is listed as an assumption.
- **Sensitivity check.** The unmitigated loss is simulated twice: with the inferred links and with verified links only. For N1,
  €279,581 of the €365,367 lost margin rests on verified links; **€85,786 depends on the unverified Polyvest → Baltic
  Compounds link**, so a buyer knows which part to confirm first.
- **No invented figures.** The LLM never produces a number: the recommendation is a template over sim results, an LLM-polished
  e-mail is discarded if any figure differs from the template, and a chat summary with a number not in the facts is dropped. Tests check that every figure in the
  recommendation comes from the sim or the alternatives table, for every supplier and outage length.
- **Assumptions written down.** The model's assumptions (e.g. stock is not refilled during the outage, alternatives have
  limited spare capacity) are shown in the dashboard next to the results.

## Privacy and offline design
- Runs **fully offline**: without `OPENAI_API_KEY` events come from the keyword fallback and chat/e-mails from templates;
  without Neo4j the graph runs on the CSVs; without the network weather alerts and live news are empty. Every external call has a
  timeout (LLM 15 s, Neo4j 5 s, weather 3 s, weather + prices together 4 s, live news 4 s) and a fallback, so `/analyze` never fails
  because of them. If the API is down, the dashboard runs the backend in-process.
- **What leaves the machine, and only when configured:** with an OpenAI key, the news text, the RFQ template and the
  chat question with its facts (all synthetic here); weather requests send only supplier and plant coordinates to Open-Meteo
  (no key, no account); with `NEWS_LIVE=1`, one fixed search query (no company data) goes to Google News RSS;
  Neo4j holds the synthetic graph. Secrets come only from `.env` (gitignored). `run.sh` turns off
  Streamlit's usage telemetry.
- **Nothing is sent to suppliers**: e-mails are drafts a human reviews and sends.

## Data sources
| Data | Source |
|---|---|
| Suppliers, plants, products, BOM, inventory, supply links, alternatives | Synthetic, generated by `gen_data.py` (`data/*.csv`) |
| News | 4 simulated demo items in `data/news_events.json` (N1 real disruption; N2–N4 false alarms), a synthetic 12-item risk feed in `data/news_feed.json` (scanned by `GET /feed`), or any pasted text. Optional: with `NEWS_LIVE=1`, up to 10 live Google News RSS headlines join the feed; they name real companies outside our synthetic network, so they are normally filtered as not relevant |
| Weather | Open-Meteo 7-day forecast at each affected supplier and plant: heavy rain ≥ 30 mm/day, gusts ≥ 75 km/h, heat ≥ 35 °C (`backend/weather.py`). For the demo, `./run.sh --demo-weather` (`WEATHER_DEMO=1`) adds one storm alert at Polyvest marked `"source": "illustrative"`, not a forecast |
| Prices | Illustrative 12-week ethylene, PE100 and PP series (`data/prices.csv`), not market data; alert above ±15 % |

## Run
```bash
./run.sh              # creates .venv, installs requirements, starts API :8000 + dashboard :8501, opens the browser
./run.sh --offline    # same, ignoring .env: keyword extraction, CSV graph
./run.sh --demo-weather   # adds ONE illustrative storm alert at Polyvest (Antwerp), labelled "illustrative"; combines with --offline
NEWS_LIVE=1 ./run.sh      # adds live Google News RSS headlines to the risk feed (off by default; --offline turns it off)
.venv/bin/python -m unittest    # 175 tests, offline (the Neo4j parity test runs only if Aura is reachable)
```
Needs Python 3.11+ (macOS: `brew install python@3.12`). The first start needs internet to install the requirements; after that `--offline` runs without a network. Other ports: `API_PORT=8010 UI_PORT=8511 ./run.sh`.
Logs: `.venv/logs/`. Manual start: `.venv/bin/uvicorn backend.api:app --port 8000` and
`.venv/bin/streamlit run app/app.py`.

### Secrets and Neo4j (optional)
Put secrets in `.env` (gitignored, see `.env.example`); `run.sh` loads it. With `NEO4J_URI`, `NEO4J_USER` (Aura's file
calls it `NEO4J_USERNAME`) and `NEO4J_PASSWORD` set, `backend/graph.py` traces the impact with Cypher on Neo4j
(`graph.source = "neo4j"`). If Neo4j is missing, down or slower than 5 s, it uses the same rule on the CSVs (`"csv"`)
and retries Neo4j after 60 s.

Load or reload the database (deletes everything in it first, so use a dedicated instance):
```bash
set -a && . ./.env && set +a
SSL_CERT_FILE="$(.venv/bin/python -c 'import certifi; print(certifi.where())')" .venv/bin/python load_neo4j.py
```
`SSL_CERT_FILE` is only needed on Python builds without a system CA store (python.org on macOS): there TLS to Aura fails
with `CERTIFICATE_VERIFY_FAILED`. `graph.py` handles this itself. Useful queries: `queries.cypher`.

## Limits
- Synthetic data for one fictional company (2 plants, 7 products); real use needs ERP stock, BOM and supplier data.
- The simulation is linear and deterministic: shares are fixed, stock is not refilled during the outage, demand does
  not change, prices are constant per alternative.
- Mitigation fills each gap with the cheapest available alternative and does not exclude one flagged with
  `upstream_risk`; the recommendation shows the flag, the buyer decides.
- Without an LLM, events are recognised only if the text names a supplier in our data; outage length defaults to
  4 weeks when the text gives none.
- Weather covers the next 7 days with coarse thresholds; prices are illustrative, not a market feed.
- E-mails are drafts; there is no supplier portal or ERP integration.
