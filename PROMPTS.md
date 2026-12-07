# Prompts (copy-paste)

## 0) Person who creates the repo (Claude Code, in the TierN_Project folder)
```
This folder is a hackathon project (Tier-N Supply Chain Risk). Read CLAUDE.md and PLAN.md. Then: (1) git init, .gitignore (.env, __pycache__, .venv, *.pyc), .env.example (OPENAI_API_KEY, NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD), first commit; (2) `gh repo create tiern-risk --private --source=. --push`; (3) add 3 teammates as collaborators (ask me for their usernames). Change nothing else. At the end, print the repo URL.
```

## C) Claude Max owner (integrator)
```
Clone the repo. Read CLAUDE.md, PLAN.md and SPEC_C_MAX.md; I own package C. Start with M0 in the SPEC; commit+push at the end of every milestone and write a short status. Only change your own files (backend/api.py, sim.py, tests/, README.md); in other files only create the M0 stubs.
```

## A) Events + LLM (Pro)
```
Clone the repo, read CLAUDE.md and PLAN.md; I own package A. Files: backend/events.py, chat.py, mail_draft.py (the stubs arrive with C's M0 push; if not, create them yourself following the contract). Use the OpenAI API (model: gpt-4o-mini or the cheapest sufficient model available, force JSON output). extract_event: of the 4 items in data/news_events.json, N1 must be relevant=True (S11, ~4 weeks) and N2-N4 relevant=False; match supplier names against data/suppliers.csv, invent nothing. chat.answer: rely only on graph/sim results, return an evidence list. draft_email: a short, professional e-mail to an alternative supplier asking for availability/price/delivery; never send it. If OPENAI_API_KEY is missing, fall back to a template. Only change your own files; small commits, pull --rebase, push.
```

## B) Neo4j (Pro)
```
Clone the repo, read CLAUDE.md and PLAN.md; I own package B. 1) Walk me step by step through setting up Neo4j Aura Free, then run load_neo4j.py and verify the counts. 2) backend/graph.py: get_graph(disrupted) returns the shape in the contract; affected = nodes/edges downstream of the disrupted supplier (via Cypher, along the SUPPLIES chain). Without Neo4j, produce the same result from the CSVs (plain Python, not networkx). 3) Cypher queries: all Tier-1/2/3 suppliers of a product, single-source risk of a material, unverified (verified=false) links. Document them all in backend/queries.cypher. Only change your own files.
```

## D) Dashboard (Pro)
```
Clone the repo, read CLAUDE.md and PLAN.md; I own package D. app/app.py: Streamlit, connecting to the backend REST API (default http://localhost:8000); if the API is unavailable, run on mock JSON. Page: news picker (N1-N4) + "Analyze"; show the reason for a false alarm; dependency graph (solid line = verified, dashed = inferred, affected in red; pyvis or graphviz); map (suppliers lat/lon); 2/4/8 week slider and mitigation on/off comparison (lost meters, margin €, extra cost); stock coverage and first shortage day; alternative supplier table (ready_in_days, qualification); e-mail drafts; assumptions box and an "all data is synthetic" notice; chat box (/chat). Clean and simple. Only change app/app.py.
```
