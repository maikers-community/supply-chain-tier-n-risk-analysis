# Tier-N Supply Chain Risk Intelligence: Plan (4 people)

**One sentence:** A news item arrives → an LLM extracts the event → the Neo4j graph traces Tier-3→Tier-1→plant→product → a simulation computes stock/production/€ impact → alternative suppliers + draft e-mails + dashboard.

**What to stress to the jury (from the brief):** (1) verified vs. inferred dependencies, (2) assumptions stated explicitly, (3) 2 / 4 / 8 week scenarios, (4) interactive dashboard.

## Architecture
```
news_events.json / RSS ──► [A] Event extraction (LLM) ──► {company, material?, weeks, location}
                                         │
data/*.csv ──► [B] Neo4j graph ◄─────────┤  (load_neo4j.py)
                     │ Cypher / GraphRAG
                     ▼
              [C] sim.py (ready) ──► JSON result ──► [D] Dashboard + chat + e-mail drafts
```
Graph schema: `(Supplier|Plant)-[:SUPPLIES {material,share,lead_days,verified,evidence}]->(...)`,
`(Product)-[:USES]->(Material)`, `(Product)-[:MADE_AT]->(Plant)`, `(Plant)-[:HOLDS {stock_t,...}]->(Material)`, `(Supplier)-[:CAN_SUPPLY {...}]->(Material)`.

## Work split
| Person | Package | Output |
|---|---|---|
| **1 (Claude Max): Integrator** | **C: Simulation + API.** FastAPI on top of `sim.py` (`/event`, `/simulate`, `/chat`), end-to-end wiring | working backend |
| **2 (Pro)** | **B: Neo4j.** Aura Free sign-up, run `load_neo4j.py`, Cypher queries (affected products, path tracing), coordinates for the map | graph + query library |
| **3 (Pro)** | **A: Events + LLM.** News → structured event (OpenAI), GraphRAG chat ("What if the main polymer supplier cannot deliver for 4 weeks?"), draft supplier e-mail, Open-Meteo weather, news filtering (N2/N3/N4 must not be false alarms) | `events.py`, `chat.py`, `mail_draft.py` |
| **4 (Pro)** | **D: Dashboard.** Streamlit (fast) or React: dependency graph (verified = solid, inferred = dashed), map, 2/4/8 week scenario slider, before/after (mitigation), € impact, demo flow | `app.py` |

OpenAI tokens: runtime LLM calls (event extraction, chat, e-mail). Claude: writing code. If Pro accounts hit limits, hand out small, independent pieces.

## Timeline (confirm the submission time with the organizers!)
1. **First 60 min:** everyone sets up the repo, `python3 gen_data.py`, Neo4j is loaded, contracts are fixed (sim JSON format below).
2. **60–150 min:** each package finishes its part (can work independently with mock data).
3. **150–210 min:** integration, end-to-end 7-step demo.
4. **Last 60 min:** demo rehearsal, README, backup video/screen recording, code freeze.

## Demo flow (the 7 steps from the brief)
1. News N1 arrives → company (Polyvest) and material (PE100/PP) are recognized. N2–N4 are rejected as false alarms.
2. The graph traces Tier-2 (Polyvest, disrupted) → Tier-1 (Rhein Polymer Handel, Baltic Compounds) → Hamm/Poznań → materials (PE100, PP) → products; **the Polyvest → Baltic Compounds link is marked "inferred"** (customs/shipping data), Polyvest → Rhein is verified (supplier declaration). Rhine Crackers (Tier-3) is upstream of Polyvest and not affected in N1.
3. Stock coverage: Hamm PE100 has about 8 days of full coverage; with partial supply loss, shortage starts around day 26.
4. 4-week scenario (slider 2/4/8).
5. Without mitigation: ~165k m lost, ~€365k margin. With mitigation: ~15k m, ~€40k margin + ~€63k extra cost (spot buying). 8 weeks: 646k m → 53k m.
6. Alternatives: Gulf/Iberia immediately (no qualification needed, but limited capacity); Adria/Egeus/AsiaPoly need 30–45 days of qualification.
7. Draft e-mails (availability, price, delivery) + recommendation.

## Next tasks (after M1)
- **C:** `stock_t_by_day` in `sim.simulate`; `GET /weather`; merge e-mail drafts per supplier (one e-mail listing all its materials, not two to S08).
- **A:** LLM path in `extract_event` (keep `keyword_event` as fallback), `chat.answer` grounded in sim/graph, `draft_email` via LLM with template fallback, `weather_alerts`.
- **B:** Neo4j load + Cypher in `graph.py`, CSV fallback stays.
- **D:** runway chart (plotly: stock per day, no mitigation vs mitigated, line at alternative arrival), weather panel, `st.cache_data` on `/analyze` so reruns don't recompute.

## 3-minute pitch
1. Problem (20 s): companies only see their direct suppliers.
2. Pick N1: Polyvest and PE100/PP recognised; N2–N4 shown as filtered false alarms.
3. Graph turns red; the dashed Baltic→Polyvest link is "inferred".
4. 4 weeks: first shortage day, lost meters, € margin; runway chart no mitigation vs mitigated.
5. Ranked alternatives (ready-in days, qualification) and RFQ drafts.
6. Chat: "What if our main polymer granulate supplier cannot deliver for four weeks?"
7. Assumptions panel. Close (15 s): from reactive to proactive risk management.

Integration checkpoints: everything merged and running on `main` at 3:00 and 5:00; feature freeze at 6:30, bug fixes only after.

## Sim output contract (`sim.simulate(supplier_id, weeks, mitigate)`)
`affected_paths[]`, `inventory_coverage_days{}`, `first_shortage_day{}`, `affected_products[]`, `total_lost_meters/margin_eur/revenue_eur`, `mitigation_extra_cost_eur`, `mitigation_volumes_t{}`.

## Assumptions (shown in the dashboard; honesty earns points)
All data is synthetic (`gen_data.py`). Share ratios are taken as supply dependency. Delay = lead_days + the supplier's buffer_days. Alternative capacity is limited (industry-wide shortage). PE100/PP need qualification time at a new supplier. Stock only decreases by the amount of lost input.

## Risks / open questions
- **If the organizers provide a dataset**, convert it to the `data/*.csv` schema and adapt `load_neo4j.py`. Saves time.
- Submission time, jury criteria and presentation length are unknown → ask at kick-off.
- Neo4j Aura Free sign-up takes a few minutes; do it early. Live GDELT/RSS is optional; `news_events.json` is enough for the demo.
- Fallback: if the network fails, run the same queries with NetworkX instead of Neo4j (sim.py already computes the graph independently).

## Already done
`gen_data.py` (synthetic data), `data/*.csv` + `news_events.json`, `sim.py` (tested), `load_neo4j.py` (syntax checked, not yet run against Neo4j).
