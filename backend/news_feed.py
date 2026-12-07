"""External risk monitoring over a news feed. Owner: A.
Two sources, both through events.extract_event (LLM if OPENAI_API_KEY is set, keyword fallback otherwise):
- data/news_feed.json: SYNTHETIC items (fictional or our own synthetic supplier names). Always present; the offline fallback.
- Live: Google News RSS search for petrochemical/polymer disruptions (real headlines, no key, 4 s timeout).
  Real news names real companies, which are not in our synthetic supplier network, so live items are normally
  filtered as not relevant: they show the filter working on real text. Opt-in: NEWS_LIVE=1 turns it on
  (default off, so tests and offline demos never touch the network).
Live items are registered so /analyze {"feed_id": "L..."} finds them (see register_live).
"""
import hashlib
import json
import os
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from html import unescape

import requests

from backend import events

FEED_FILE = os.path.join(events.D, "news_feed.json")
WORKERS = 6  # with an LLM key each item is one ~2-4 s call: scan in parallel

LIVE_URL = "https://news.google.com/rss/search"
LIVE_QUERY = ('(polyethylene OR polypropylene OR petrochemical OR "ethylene cracker" OR PVC) '
              '(shutdown OR fire OR explosion OR "force majeure" OR strike OR outage) when:7d')
LIVE_SOURCE = "Google News RSS (live)"
LIVE_TIMEOUT_S = 4
LIVE_MAX_ITEMS = 10
LIVE_CACHE_S = 900  # one fetch per 15 min at most
LIVE_ITEMS: dict[str, dict] = {}  # id -> item, every live item seen since start (for /analyze by feed_id)
_live = {"at": 0.0, "items": []}
_live_lock = threading.Lock()


def load_feed() -> list[dict]:
    with open(FEED_FILE, encoding="utf-8") as f:
        return json.load(f)


def text(item: dict) -> str:
    """The text /analyze should get for a feed item (same format as news_events.json)."""
    return f"{item['headline']}. {item['body']}"


def live_on() -> bool:
    return os.getenv("NEWS_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}


def parse_rss(xml_text: str) -> list[dict]:
    """Google News RSS -> feed items (same shape as news_feed.json plus source, url)."""
    out = []
    for it in ET.fromstring(xml_text).iter("item"):
        title = unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        if not title or not link:
            continue
        publisher = (it.findtext("source") or "").strip()
        if publisher and title.endswith(" - " + publisher):
            title = title[: -len(publisher) - 3]
        try:
            day = parsedate_to_datetime(it.findtext("pubDate") or "").date().isoformat()
        except (TypeError, ValueError):
            day = ""
        body = re.sub(r"<[^>]+>", " ", unescape(it.findtext("description") or ""))
        body = re.sub(r"\s+", " ", body).strip() or title
        out.append({"id": "L" + hashlib.sha1(link.encode()).hexdigest()[:6], "date": day, "headline": title,
                    "body": body, "synthetic": False, "url": link,
                    "source": f"{LIVE_SOURCE} · {publisher}" if publisher else LIVE_SOURCE})
        if len(out) >= LIVE_MAX_ITEMS:
            break
    return out


def fetch_live() -> list[dict]:
    """Live items, cached LIVE_CACHE_S; [] unless NEWS_LIVE=1, and [] offline, slow (>4 s) or on any error."""
    if not live_on():
        return []
    with _live_lock:
        if time.time() - _live["at"] < LIVE_CACHE_S:
            return _live["items"]
        try:
            r = requests.get(LIVE_URL, timeout=LIVE_TIMEOUT_S,
                             params={"q": LIVE_QUERY, "hl": "en-US", "gl": "US", "ceid": "US:en"})
            r.raise_for_status()
            items = parse_rss(r.text)
        except Exception:
            items = []  # offline or changed format: the synthetic feed still works
        _live.update(at=time.time(), items=items)
        register_live(items)
        return items


def register_live(items: list[dict]) -> None:
    """Make live items findable by id: here (LIVE_ITEMS) and in backend.api.FEED if the API is loaded,
    so POST /analyze {"feed_id": "L..."} works without an api.py change."""
    LIVE_ITEMS.update({n["id"]: n for n in items})
    api = sys.modules.get("backend.api")
    if api is not None and isinstance(getattr(api, "FEED", None), dict):
        api.FEED.update({n["id"]: n for n in items})


def scan_feed() -> list[dict]:
    """-> [{id, date, headline, relevant, supplier_id, material, weeks, confidence, method, rationale}],
    relevant first, then by confidence and date (newest first). material = comma-separated material ids.
    Synthetic items from news_feed.json, plus live items (NEWS_LIVE=1, online), which also carry "source" and "url"."""
    feed = load_feed() + fetch_live()
    with ThreadPoolExecutor(WORKERS) as pool:
        evs = list(pool.map(lambda n: events.extract_event(text(n)), feed))
    rows = []
    for n, ev in zip(feed, evs):
        rows.append({"id": n["id"], "date": n["date"], "headline": n["headline"], "relevant": ev["relevant"],
                     "supplier_id": ev["company_id"], "material": ",".join(ev["materials"]) or None,
                     "weeks": ev["weeks"], "confidence": ev["confidence"],
                     "method": "llm" if ev["rationale"].startswith("LLM") else "keyword", "rationale": ev["rationale"],
                     **({"source": n["source"], "url": n["url"]} if n.get("url") else {})})
    rows.sort(key=lambda r: r["date"], reverse=True)
    rows.sort(key=lambda r: (not r["relevant"], -r["confidence"]))  # stable: date order kept within ties
    return rows
