# Pitch: Tier-N Supply Chain Risk Intelligence

Built around what the jury evaluates (PLAN.md, from the brief): **verified vs inferred dependencies**, **assumptions stated
explicitly**, **2 / 4 / 8 week scenarios**, an **interactive dashboard**, and the 7-step flow from news to RFQ.
All figures below are from `sim.py` on the synthetic data (N1, Polyvest, 4 weeks unless stated). Re-check them in the app
before going on stage, since they change if the data or `sim.py` changes. DEMO.md has the click-by-click script.

## Slides (6)

### 1. Problem
- A pipe maker (PolyPipe, plants in Hamm and Poznań) sees its **Tier-1** suppliers only.
- Disruptions start at **Tier-2/3** (a cracker fire, a polymer plant shutdown) and reach the plant weeks later as an empty silo.
- By the time Tier-1 calls, the cheap and fast alternatives are already booked by competitors.

### 2. Solution
One screen from news to action:
**news feed → disrupted company → multi-tier graph → day-by-day stock and production simulation → ranked alternatives
→ order recommendation → RFQ drafts**, plus a Q&A that answers "what if" questions from the same simulation.

### 3. Live demo flow
1. **Live risk feed** (12 synthetic headlines, `data/news_feed.json`): 3 flagged as relevant (Rhine Crackers fire,
   Baltic Refinery strike, Vinylis flood); traps filtered out (same city, look-alike name "Polyvesta Foods",
   fire at a company outside our network, good news about a supplier). In the app: the **Signals** tab,
   then **Source → Risk feed** to analyse an item (e.g. F01 Rhine Crackers, a Tier-3 fire).
2. **Analyze N1**: Polyvest Petrochemicals, Antwerp, about 4 weeks, PE100 and PP. We are not a direct customer of Polyvest.
3. **Impact**: graph Tier-2 → Tier-1 → plants → pipes; the dashed Polyvest → Baltic Compounds link is *inferred*.
   Hamm has **8 days** of full PE100 cover, first shortage on **day 26**. Without action: **165,181 m** of pipe and
   **€365,367** margin lost. Outage duration: 2 weeks 14,202 m (mitigation avoids all of it for €31,961), 8 weeks 646,081 m.
4. **Alternatives and recommendation**: Gulf Polymers and Iberia Resins are ready in 9–10 days, no qualification needed;
   Adria, Egeus and AsiaPoly need 30–45 days of qualification. Recommendation: 297 t PE100 + 195 t PP from Gulf,
   233 t PE100 + 52 t PP from Iberia. Loss drops to **14,941 m / €39,725** for **€62,754** extra spot cost.
5. **RFQ draft**: tons and delivery date from the simulation, asks for spot price and fastest lead time. A human sends it.
6. **Chat**: "What happens if our main supplier of polymer granulate cannot deliver for four weeks?" (the brief's own question: a separate what-if on our largest direct
   supplier of polymer granulate, Rhein Polymer Handel). The answer comes in three parts:
   verified facts, inferred dependencies, assumptions.
7. *(Optional)* External signals: a PE100 price alert (+20%, illustrative series), and with `./run.sh --demo-weather`
   (`WEATHER_DEMO=1`) one storm alert at the Antwerp site, labelled "illustrative".

### 4. Why the numbers are trustworthy
- **Deterministic simulation**: same input, same output, and every impact figure on screen comes from `sim.py` or the data files
  (weather and price signals are labelled as forecast or illustrative).
- **The LLM never computes**: it only reads news and polishes wording. A polished e-mail or chat summary that contains a
  number not in the simulation output is thrown away, and the template is used instead.
- **Verified vs inferred**: 31 links verified (contract, supplier declaration, public report), 3 inferred (customs data,
  trade press), drawn dashed and listed as assumptions.
- **Sensitivity**: of the €365,367 lost margin, **€85,786 depends on the one unverified Polyvest → Baltic link**.
  This tells the buyer exactly which link to confirm first.
- **Assumptions written down** next to the results (stock not refilled during the outage, fixed supply shares, limited spare capacity).

### 5. Privacy and offline design
- Runs **without internet and without an LLM key**: keyword extraction (English and German), template e-mails and chat,
  CSV graph instead of Neo4j, cached or empty weather.
- Every external call has a timeout and a fallback; `/analyze` cannot fail because of them.
- What can leave the machine, only when configured: news text, templates and chat facts to OpenAI (with a key);
  the coordinates of affected supplier **and plant** sites to Open-Meteo (no key, no account); with `NEWS_LIVE=1`
  (off by default) one fixed search query, without any company data, to Google News RSS.
  No ERP data is needed for the demo. Nothing is ever sent to suppliers automatically.

### 6. Business value
- **Weeks of warning**: in N1 the first shortage is on day 26, about three weeks to act after the news.
- **Avoided loss in the demo case**: lost margin €365,367 → €39,725 (€325,642 avoided) for €62,754 of extra purchasing.
- **Faster procurement**: ranked alternatives with qualification time, RFQ drafts ready in seconds.
- **Prioritised due diligence**: the sensitivity check shows which unverified link carries the most risk.

## Likely jury questions (short, honest answers)

1. **Is this real data?**
   No. All companies, plants, volumes and prices are synthetic (`gen_data.py`), and so are the news items. The price series is
   labelled illustrative, and so is the optional demo weather alert. Real: the weather forecast (Open-Meteo) and, only
   with `NEWS_LIVE=1`, live headlines from Google News RSS.
2. **Can the LLM invent numbers?**
   No. Numbers come only from the simulation and the data files. The LLM extracts the event and polishes text. If its text
   contains a figure that is not in the simulation output, we discard it and show the template. Tests check this.
3. **What happens without OpenAI or without internet?**
   Everything still works: keyword extraction (tested on English and German phrasings), template e-mails and chat,
   CSV graph, cached or empty weather. We tested the whole suite with the network blocked.
4. **How would this work with real ERP data?**
   The simulation reads plain tables: stock, consumption, safety stock, BOM, supplier links with shares and lead times,
   and alternatives. An ERP/MRP export (e.g. SAP MM stock and purchasing data) maps onto those CSVs. Tier-2/3 links come from supplier
   declarations, and where those are missing, from customs and trade data marked as inferred. That mapping is the main integration work.
5. **How is Neo4j used?**
   The supply network is a graph (suppliers, plants, products, materials). The impact trace from a disrupted
   company down to products runs as a Cypher query on Neo4j Aura. The same rule runs on the CSVs as a fallback, and a test
   checks both give identical graphs for every supplier.
6. **How do you tell verified from inferred links?**
   Each link carries its evidence (contract, supplier declaration, public report, customs data, trade press). Inferred links
   are dashed, listed as assumptions, and the sensitivity check shows how much of the loss depends on them.
7. **What are the limits?**
   One fictional company. The simulation is linear: fixed shares, no stock refill during the outage, no demand changes,
   no price dynamics. The risk feed is mainly a curated synthetic set; the optional live feed (`NEWS_LIVE=1`, off by default:
   up to 10 Google News RSS headlines, 4 s timeout, synthetic fallback) brings real headlines, but they name real companies
   outside our synthetic network, so they are filtered as not relevant. The keyword fallback only knows our own supplier names.
8. **What are the next steps?**
   Turn the optional live news feed (`NEWS_LIVE=1`, Google News RSS today) into a continuous source with more feeds
   (e.g. GDELT, trade press) and our real supplier names, so live items can match. Load real ERP stock and BOM data. Confirm inferred links
   with suppliers, prioritised by the sensitivity check. Add price impact to the simulation. Run continuous monitoring with alerts
   instead of on-demand analysis.
