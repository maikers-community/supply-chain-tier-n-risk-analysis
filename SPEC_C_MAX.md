# SPEC: Package C (Max account): backend, simulation, integration
You are the integrator. Everyone depends on you; ship the skeleton first, then deepen. Read CLAUDE.md + PLAN.md.

## Order of work (stop and push at each milestone)
**M0 (≤25 min) Skeleton, unblocks the team.** Create `backend/{api,graph,events,chat,mail_draft}.py`, `app/app.py` with the contract signatures from CLAUDE.md, each returning plausible MOCK data (graph.py may already read CSVs). `.env.example`, `.gitignore`, `requirements.txt` (exists). `uvicorn backend.api:app` must start; `/health` ok. Commit + push to main, tell team.
**M1 (≤60 min) Real orchestration in `backend/api.py`.** `POST /analyze`:
1. get news text (by `news_id` from data/news_events.json or raw `text`); `events.extract_event` → if `relevant` is false return early with the reason (no simulation).
2. `weeks` = request override or event weeks.
3. `sim.simulate(company_id, weeks, mitigate=False)` and `(…, True)`.
4. `graph.get_graph([company_id])` for the dependency view.
5. alternatives = from `data/alternatives.csv` for affected materials (exclude disrupted supplier), annotate: ready_in_days (= lead + qualification), spare capacity, price, `needs_qualification`.
6. emails = `mail_draft.draft_email` for the top 3 alternatives (concurrently).
7. assumptions = fixed list (see PLAN.md "Assumptions") + any inferred edges used (verified=0) listed explicitly.
Return the JSON shape in CLAUDE.md. Also `/simulate`, `/chat`, `/graph`, `/news`, `/health`. CORS open for Streamlit. Response < 3 s when OpenAI calls are mocked.
**M2 (≤60 min) Sim hardening in `sim.py`** (only you edit it):
- Add `scenario_table(supplier_id)` → results for weeks 2/4/8 × mitigate on/off in one call (dashboard slider table).
- Add `sensitivity(supplier_id, weeks)` → recompute with inferred (verified=0) edges removed vs included; report the € difference ("how much of the impact depends on unverified links").
- Add unit tests `tests/test_sim.py`: no disruption → zero loss; longer outage never reduces loss; mitigation never increases lost meters; verified-only ≤ with-inferred; disrupting a Tier-3 (S16/S17/S18) is delayed vs the same loss at Tier-2.
**M3 (rest) Integration + demo.** Run the full demo from PLAN.md with A's, B's, D's real code; fix contract mismatches; add `/chat` fallback (if OpenAI/Neo4j down, answer from sim results); write `README.md` (setup, run, demo script, limits, "all data synthetic"); record a backup screen video of the working demo; freeze code 30 min before the deadline.

## Acceptance
- `curl -X POST localhost:8000/analyze -d '{"news_id":"N1"}'` returns event(company S11, relevant), no-mitigation vs mitigated sim, alternatives with ready_in_days, 3 e-mail drafts, assumptions.
- N2/N3/N4 return `relevant:false` or negligible impact, no false alarm.
- `pytest` passes. App runs with Neo4j unavailable (CSV fallback) and with OpenAI unavailable (templated text).
- No secret in git. Everything works from a fresh clone: `pip install -r requirements.txt && python gen_data.py && uvicorn backend.api:app`.

## Don't
Don't add auth, DB, queues, Docker, or new data sources. Don't rewrite others' files; send them a contract request instead. Don't spend time on styling (that is D).
