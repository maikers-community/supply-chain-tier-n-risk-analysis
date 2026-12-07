"""TierN Risk dashboard. Owner: D.  Run from the repo root: streamlit run app/app.py
Reads the REST API (API_URL, default http://localhost:8000); if it is down, runs the backend in-process.
Displays only what the API returns: no business numbers are computed here. Optional response fields
(scenario_table, sensitivity, weather, prices, market, stock_t_by_day, recommendation) are shown when present.
Show, don't tell: one event line, the outage-length cards, three answers (when, how much, what to do), the stock runway
and the affected chain fit one screen; the figures behind them sit in "Details" and in tabs.
Layout only: the runway's grey band and the end of its red bar follow the CONTRACT rule "supply is lost on days
[onset, onset + weeks*7)"; no figure is printed from them.
"""
import math
import os
import re
import sys
import textwrap
from datetime import datetime
from html import escape as esc
from urllib.parse import parse_qsl, quote

import altair as alt
import pandas as pd
import requests
import streamlit as st

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = os.environ.get("API_URL", "http://localhost:8000")
DEMO_NEWS = "N1"
WEEKS = [2, 4, 8]
TEXT, MUTED, BORDER = "#1F2328", "#6B7280", "#E5E7EB"
RED, AMBER, GREEN, GREY = "#B42318", "#B54708", "#067647", "#D0D5DD"  # red = problem, amber = affected, green = OK, grey = info
TINT = {RED: "#FEF3F2", AMBER: "#FFFAEB", GREEN: "#ECFDF3", GREY: "#FFFFFF"}
LASTS, LOW, SHORT = "stock lasts", "below safety stock", "shortage"
FILL = {LASTS: "#17B26A", LOW: "#F79009", SHORT: "#D92D20"}  # runway bars: the same meanings, lighter tints
GAP = "#DCDFE4"  # runway grey band: the supply is missing
GV_FONT = "Helvetica,Arial,sans-serif"  # Graphviz sizes boxes with Helvetica metrics; the browser draws a system font
NO_ACTION, WITH_ACTION = "No action", "With action"
SCENARIO = alt.Color("scenario:N", legend=alt.Legend(orient="top", title=None, labelLimit=0),
                     scale=alt.Scale(domain=[NO_ACTION, WITH_ACTION], range=[RED, GREEN]))
COLUMNS = {"t3": "Raw materials", "t2": "Polymer producers", "t1": "Our suppliers", "plant": "Our plants",
           "material": "Materials", "product": "Our products"}
ROLE = {1: "our supplier", 2: "their supplier", 3: "raw material source"}
SOURCES_ALL = ["Demo news", "Risk feed", "Paste text"]
EXAMPLES = ["What if our main polymer granulate supplier cannot deliver for four weeks?",
            "Which products depend on Polyvest Petrochemicals?",
            "What if Rhine Crackers stops for 6 weeks?"]
# demo news N2-N4 are deliberate false alarms: they show the system does not raise an alert for news that cannot hurt us
FALSE_ALARMS = {
    "N2": "The strike lasted one day and is already over. Our stock easily covers a delay that short.",
    "N3": "A snow warning for two days. No supplier stops producing, so our deliveries keep coming.",
    "N4": "The company is not one of our suppliers, and a profit report does not stop any delivery.",
}
IDS = re.compile(r" \((?:S|P_)\w+\)|\bS\d{2}, ")  # "Gulf Polymers Trading (S08)" -> name only, "(S11, tier 2" -> "(tier 2"


def no_ids(text: str) -> str:
    """Drop supplier/plant ids from texts the backend writes for people (names stay)."""
    return IDS.sub("", str(text))


GLOSSARY = """
- **Our supplier / their supplier / raw material source**: our supplier delivers to our plants (Tier 1). Their supplier
  delivers to our suppliers (Tier 2). The raw material source is one step further up, e.g. the cracker or refinery (Tier 3).
- **Stock runway**: one row per plant and material, in days from today (the news is day 0). Green: our stock lasts.
  Amber: below the safety stock. Red: shortage, the plant cannot make all its pipe. Grey: the supply is missing at
  our plant; it starts after the delivery time and our suppliers' own stock. Diamond: the emergency order arrives.
- **Confirmed / not confirmed link** (solid / dashed arrow): confirmed = backed by a contract, a supplier declaration or a
  public report. Not confirmed = estimated from customs, shipping or trade-press data; it may not exist.
- **With action**: buying the missing material from other suppliers, within their spare capacity.
- **Approval tests**: PE100 and PP from a new supplier must pass our tests before we can use them; this adds days.
- **Lost profit**: sales price minus cost, for the pipe we cannot make.
- **Extra cost**: what the other suppliers charge above our usual price.
- **Quote request**: an e-mail asking a supplier for price and delivery date. Drafts only: nothing is sent.
- **Data**: all companies and figures are synthetic, except the World Bank oil and gas prices and the weather forecast.
"""


def _local(path: str, payload: dict | None):
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from backend import api
    path, _, query = path.partition("?")
    q = dict(parse_qsl(query))
    return {"/news": api.news, "/health": api.health, "/feed": api.feed,
            "/graph": lambda: api.graph_endpoint(q.get("disrupted", ""), q.get("materials") == "true"),
            "/trace": lambda: api.trace_endpoint(q["product"]), "/signals": api.signals_endpoint,
            "/analyze": lambda: api.analyze(**payload), "/chat": lambda: api.chat.answer(**payload)}[path]()


def call(path: str, payload: dict | None = None) -> tuple:
    """(response JSON, api_online). Falls back to the in-process backend when the API is unreachable or older."""
    try:
        r = requests.request("GET" if payload is None else "POST", API + path, json=payload, timeout=(1, 60))
        r.raise_for_status()
        return r.json(), True
    except requests.RequestException:
        return _local(path, payload), False


@st.cache_data(show_spinner=False)
def news() -> list[dict]:
    return call("/news")[0]


@st.cache_data(show_spinner="Scanning the risk feed…")
def feed() -> list[dict]:
    """Scanned feed items, relevant first; [] if the backend has no /feed (the feed is then hidden)."""
    try:
        return call("/feed")[0]
    except Exception:
        return []


@st.cache_data(show_spinner=False)
def network() -> dict:
    """The whole network with material nodes: names for ids, and the product list."""
    try:
        return call("/graph?materials=true")[0]
    except Exception:
        return {"nodes": [], "edges": []}


@st.cache_data(ttl=900, show_spinner=False)
def watch() -> dict:
    """Weather at every site and World Bank prices, with or without a news event; refreshed every 15 minutes."""
    try:
        return call("/signals")[0]
    except Exception:  # an older API without /signals: say so instead of "no warning"
        return {}


@st.cache_data(show_spinner="Tracing the supply chain…")
def trace(product: str) -> dict:
    return call(f"/trace?product={quote(product)}")[0]


@st.cache_data(show_spinner="Analysing the supply chain…")
def analyze(news_id: str | None, text: str | None, weeks: int, feed_id: str | None = None) -> tuple:
    return call("/analyze", {k: v for k, v in (("news_id", news_id), ("feed_id", feed_id), ("text", text), ("weeks", weeks)) if v})


NODES = network()["nodes"]
NAMES = {n["id"]: n["name"] for n in NODES}
PRODUCTS = [n["id"] for n in NODES if n["type"] == "product"]


def short(material: str) -> str:
    return material.removeprefix("M_")


@st.cache_data(show_spinner=False)
def raw_names() -> dict:
    """Names of raw materials (ethylene, …), which have no node in the network graph: from the product traces."""
    out = {}
    for p in PRODUCTS:
        try:
            out |= {x["material"]: x["material_name"] for m in trace(p)["materials"] for x in m["links"]}
        except Exception:  # an older API without /trace and no local fallback: the id is shown instead
            pass
    return out


def mname(material: str) -> str:
    """"M_PE100" -> "PE100 granulate"."""
    return NAMES.get(material) or raw_names().get(material) or short(material)


def mshort(material: str) -> str:
    """Grade name for one-line texts: "PE100 granulate" -> "PE100", "PVC-U resin compound" -> "PVC-U"; other names in full."""
    first = mname(material).split()[0]
    return first if first.isupper() or any(c.isdigit() for c in first) else mname(material)


def and_list(items: list[str]) -> str:
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def first_day(days: dict) -> str:
    return f"day {min(days.values())}" if days else "never"


def day_month(d: str | None) -> str:
    """"2026-12-07" -> "7 Dec 2026" (the API's date, only reformatted)."""
    try:
        x = datetime.strptime(str(d), "%Y-%m-%d")
        return f"{x.day} {x:%b %Y}"
    except ValueError:
        return str(d or "")


def pair_label(key: str) -> str:
    """"P_HAM/M_PE100" -> "Werk Hamm · PE100 granulate" (names from the graph, no new figures)."""
    plant, mat = key.split("/", 1)
    return f"{NAMES.get(plant, plant)} · {mname(mat)}"


def lbl(text: str, tone: str = "grey") -> str:
    """Small status label. red = problem, amber = affected or not confirmed, green = OK, grey = neutral."""
    return f'<span class="lbl {tone}">{esc(text)}</span>'


def stats(cells: list[tuple[str, str, str]]) -> str:
    """Row of figures (label, value, note); every value is formatted straight from the API response."""
    return '<div class="stats">' + "".join(
        f'<div class="stat"><div class="k">{esc(k)}</div><div class="v">{esc(v)}</div><div class="s">{esc(s)}</div></div>'
        for k, v, s in cells) + "</div>"


def title(text: str, note: str = "") -> None:
    st.html(f'<div class="ttl">{esc(text)}</div>' + (f'<div class="note">{esc(note)}</div>' if note else ""))


def intro(text: str) -> None:
    st.html(f'<p class="intro">{esc(text)}</p>')


def styled(chart):
    """Shared chart style: palette, light grid, muted axes."""
    return (chart.configure_axis(gridColor=BORDER, domainColor=BORDER, tickColor=BORDER, labelColor=MUTED,
                                 titleColor=MUTED, titleFontWeight="normal")
            .configure_legend(labelColor=TEXT).configure_view(strokeWidth=0))


def kind_of(n: dict) -> str:
    if n["type"] == "supplier":
        return ROLE.get(n["tier"], "supplier")
    if n["type"] == "material":
        return "component" if n.get("category") == "component" else "material"
    return {"plant": "our plant", "product": "our product"}.get(n["type"], n["type"])


def dot(g: dict, disrupted: str, alts: dict[str, str], focus: bool = False) -> str:
    """Graphviz DOT, left to right: raw materials → polymer producers → our suppliers → plants → materials → products.
    focus: only the disrupted supplier, its direct inputs, everything it reaches and the alternatives."""
    nodes = {n["id"]: n for n in g["nodes"]}
    for sid, name in alts.items():  # alternatives that do not supply us yet still get a node
        nodes.setdefault(sid, {"id": sid, "name": name, "type": "supplier", "tier": 1, "affected": False})
    if focus:
        keep = {i for i, n in nodes.items() if n["affected"] or i == disrupted or i in alts}
        keep |= {e["src"] for e in g["edges"] if e["dst"] == disrupted}
        nodes = {i: n for i, n in nodes.items() if i in keep}
    cols = {"t3": [], "t2": [], "t1": [], "plant": [], "material": [], "product": []}
    out = ['digraph { rankdir=LR; bgcolor="transparent"; newrank=true; nodesep=0.12; ranksep=0.3; pad=0.02;',
           f'node [shape=box, style="rounded,filled", fontname="{GV_FONT}", fontsize=14, penwidth=1.3, margin="0.08,0.04"];',
           f'edge [fontname="{GV_FONT}", fontsize=11, fontcolor="{MUTED}", arrowsize=0.55];']
    for n in nodes.values():
        cols.setdefault(f"t{n['tier']}" if n["type"] == "supplier" else n["type"], []).append(n["id"])
        color = RED if n["id"] == disrupted else AMBER if n["affected"] else GREEN if n["id"] in alts else GREY
        kind = kind_of(n)
        name = "<BR/>".join(map(esc, textwrap.wrap(n["name"], 12, break_long_words=False)))
        label = f'<{name}<BR/><FONT POINT-SIZE="11" COLOR="{MUTED}">{esc(kind)}</FONT>>'
        tip = f"{n['name']} · {kind}".replace('"', "'")
        out.append(f'"{n["id"]}" [label={label}, color="{color}", fillcolor="{TINT[color]}", '
                   f'fontcolor="{MUTED if color == GREY else TEXT}", tooltip="{tip}"];')
    for e in (e for e in g["edges"] if e["src"] in nodes and e["dst"] in nodes):
        share = f", {e['share']:.0%} of their supply" if e["share"] is not None else ""  # hover text: labels would shrink the graph
        evidence = str(e.get("evidence", "")).replace('"', "'")
        tip = f"{'confirmed' if e['verified'] else 'not confirmed (estimated)'} · {mname(e['material'])}{share} · {evidence}"
        out.append(f'"{e["src"]}" -> "{e["dst"]}" [style={"solid" if e["verified"] else "dashed"}, '
                   f'color="{AMBER if e["affected"] else GREY}", penwidth={1.6 if e["affected"] else 1}, '
                   f'tooltip="{tip}"];')
    filled = [(c, ids) for c, ids in cols.items() if ids]
    for c, _ in filled:  # column header, e.g. "POLYMER PRODUCERS"
        out.append(f'"col_{c}" [shape=plaintext, style="", label=<<FONT POINT-SIZE="12" COLOR="{MUTED}"><B>'
                   f'{esc(COLUMNS.get(c, c).upper())}</B></FONT>>];')
    out += ["{rank=same; " + " ".join(f'"{i}";' for i in [f"col_{c}", *ids]) + "}" for c, ids in filled]
    out += [f'"col_{a[0]}" -> "col_{b[0]}" [style=invis];' for a, b in zip(filled, filled[1:])]  # keep column order
    return "\n".join(out + ["}"])


def legend(alternative: bool = True, hover: str | None = None) -> None:
    boxes = [(RED, "stopped supplier"), (AMBER, "hit by the outage")]
    boxes += [(GREEN, "can step in (alternative)")] if alternative else []
    st.html('<div class="legend">' + "".join(f'<span><span class="dot" style="border-color:{c};background:{TINT[c]}">'
                                            f"</span>{t}</span>" for c, t in boxes + [(GREY, "not affected")])
            + '<span><span class="ln"></span>confirmed link</span>'
              '<span><span class="ln dashed"></span>not confirmed (estimated)</span>'
              f"<span>{hover or 'Hover a box or a line for details.'}</span></div>")


def table(data) -> pd.DataFrame | None:
    """Best-effort DataFrame for optional fields whose exact shape may still change."""
    try:
        df = pd.json_normalize(data) if isinstance(data, list) else pd.DataFrame(data)
        return df if not df.empty else None
    except (ValueError, TypeError):
        return None


def grid(head: list[str], rows: list[list], num: int, wrap: int | None = None, widths: list[str] | None = None) -> None:
    """Small static table as HTML; columns from index `num` on are right-aligned, column `wrap` may wrap its text.
    widths: column widths (e.g. "40%"): every cell wraps, so all columns fit the panel."""
    n = lambda i: f' class="{"n" if i >= num else ""}{" w" if i == wrap else ""}"'  # noqa: E731
    w = lambda i: f' style="width:{widths[i]}"' if widths else ""  # noqa: E731
    st.html(f'<table class="t{" wrap" if widths else ""}"><tr>'
            + "".join(f"<th{n(i)}{w(i)}>{esc(h)}</th>" for i, h in enumerate(head)) + "</tr>"
            + "".join("<tr>" + "".join(f"<td{n(i)}>{esc(str(v))}</td>" for i, v in enumerate(r)) + "</tr>" for r in rows)
            + "</table>")


def show(data) -> None:
    df = table(data)
    if df is not None:
        st.dataframe(df, hide_index=True)
    else:
        st.json(data, expanded=False)


CSS = """<style>
:root{--text:#1F2328;--muted:#6B7280;--border:#E5E7EB;--red:#B42318;--amber:#B54708;--green:#067647;--blue:#1D4ED8}
[data-testid="stAppDeployButton"],[data-testid="stDecoration"],footer{display:none!important}
[data-testid="stHeader"]{background:transparent;height:2.25rem}
[data-testid="stMainBlockContainer"]{padding:.75rem 1.75rem 2rem;max-width:1680px}
[data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"]{gap:.5rem}
[data-testid="stSidebarHeader"]{height:2rem;margin-bottom:0}
[data-testid="stSidebarUserContent"]{padding-top:0}
[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]{gap:.45rem}
[data-testid="stApp"]{font-variant-numeric:tabular-nums}
.brand{font-weight:700;font-size:1.1rem;letter-spacing:-.01em;margin-top:-.4rem}
.meta,.note{color:var(--muted);font-size:.8rem}
.intro{color:var(--muted);font-size:.88rem;margin:.1rem 0 .2rem}
.ttl{font-weight:600;font-size:.95rem}
.side{font-weight:600;font-size:.9rem;margin-top:.3rem}
.lbl{display:inline-block;font-size:.66rem;font-weight:600;letter-spacing:.05em;text-transform:uppercase;line-height:1.35;
  padding:0 .35rem;border:1px solid currentColor;border-radius:3px;vertical-align:.12em;margin-right:.35rem;white-space:nowrap}
.lbl.red{color:var(--red)}.lbl.amber{color:var(--amber)}.lbl.green{color:var(--green)}.lbl.grey{color:var(--muted)}
.lbl.solid.red{background:var(--red);border-color:var(--red);color:#fff}
.lbl.solid.grey{background:#667085;border-color:#667085;color:#fff}
.red-t{color:var(--red)}.amber-t{color:var(--amber)}.green-t{color:var(--green)}.grey-t{color:var(--muted)}
/* event bar: what happened, one line */
.evbar{display:flex;align-items:baseline;gap:.6rem;background:#fff;border:1px solid var(--border);border-left:4px solid var(--red);
  border-radius:6px;padding:.45rem .9rem;margin-right:2.5rem;font-size:1rem;line-height:1.4}
.evbar.ok{border-left-color:#667085}
.evbar .what{flex:1;min-width:0}
.evbar .src{color:var(--muted);font-size:.78rem;white-space:nowrap}
.evbar .src a{color:var(--muted)}
.why{color:var(--muted);font-size:.86rem;margin:-.1rem 0 0 .2rem}
.role{display:inline-block;font-size:.72rem;color:var(--muted);background:#F2F4F7;border-radius:3px;padding:0 .35rem;
  vertical-align:.1em;margin:0 .15rem;white-space:nowrap}
/* clickable cards: a transparent button covers the card (news picker, outage length) */
[class*="st-key-card_"],[class*="st-key-cardon_"],[class*="st-key-wk_"],[class*="st-key-wkon_"]{position:relative;
  background:#fff;border:1px solid var(--border);border-radius:6px;padding:.45rem .65rem}
[class*="st-key-cardon_"],[class*="st-key-wkon_"]{border-color:var(--blue);box-shadow:inset 0 0 0 1px var(--blue);background:#F5F8FF}
[class*="st-key-card_"]:hover,[class*="st-key-wk_"]:hover{border-color:#98A2B3}
[class*="st-key-card"]:has(button:focus-visible),[class*="st-key-wk"]:has(button:focus-visible){outline:2px solid var(--blue)}
[class*="st-key-pick_"],[class*="st-key-dur_"]{position:absolute!important;inset:0;width:auto!important;z-index:2;margin:0!important}
[class*="st-key-pick_"] button,[class*="st-key-dur_"] button{width:100%;height:100%;min-height:0;opacity:0;cursor:pointer}
.pick .h{font-size:.84rem;font-weight:600;line-height:1.3}
.pick .m{font-size:.74rem;color:var(--muted);margin-top:.2rem}
.pick .r{font-size:.76rem;font-weight:600;margin-top:.15rem}
.st-key-durations{align-items:stretch}
[class*="st-key-wk_"],[class*="st-key-wkon_"]{flex:1 1 0;min-width:0;padding:.35rem .7rem}
.dur .k{font-size:.72rem;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--muted)}
[class*="st-key-wkon_"] .dur .k{color:var(--blue)}
.dur .k .own{text-transform:none;letter-spacing:0;font-weight:500;margin-left:.3rem}
.dur .v{font-size:.98rem;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.durlbl{color:var(--text);font-size:.8rem;font-weight:600;line-height:1.25;width:8.2rem;align-self:center}
.durlbl .note{font-weight:400;font-size:.72rem;margin-top:.1rem}
/* three answers */
.st-key-answers{align-items:stretch}
.st-key-runway_head{flex-wrap:nowrap}
.st-key-answers>div{flex:1 1 0;min-width:0}.st-key-answers>div:last-child{flex-grow:1.5}
[class*="st-key-ans_"]{flex:1 1 0;min-width:0;background:#fff;border:1px solid var(--border);border-left:4px solid #98A2B3;
  border-radius:6px;padding:.45rem .85rem;gap:.3rem}
[class*="st-key-ans_red"]{border-left-color:var(--red)}
[class*="st-key-ans_green"]{border-left-color:var(--green)}
.ans .q{color:var(--muted);font-size:.72rem;font-weight:600;letter-spacing:.05em;text-transform:uppercase}
.ans .v{font-size:1.6rem;font-weight:650;line-height:1.15;margin:.05rem 0;white-space:nowrap}
.ans .v s{color:var(--red);font-weight:500;font-size:1.15rem;text-decoration-thickness:2px}
.ans .a{font-size:.9rem;font-weight:600;line-height:1.35}
.ans .s{font-size:.84rem;line-height:1.35}
.ans .s2{font-size:.78rem;color:var(--muted);line-height:1.35}
[class*="st-key-ans_"] button{min-height:1.8rem;padding:.05rem .6rem}
/* section headers */
.sec{display:flex;align-items:baseline;flex-wrap:wrap;gap:.2rem 1rem}
.sec .ttl{font-size:1rem}
.st-key-panel_chain [data-testid="stGraphVizChart"]{display:flex;justify-content:center}
.st-key-panel_chain [data-testid="stGraphVizChart"] svg{max-width:100%;height:auto}
.legend{color:var(--muted);font-size:.75rem;display:flex;flex-wrap:wrap;align-items:center;gap:.25rem .9rem}
.sw{display:inline-block;width:1.1rem;height:.5rem;border-radius:2px;margin-right:.3rem;vertical-align:.05em}
.sw.band{height:.8rem;vertical-align:-.1em}
.dia{display:inline-block;width:.55rem;height:.55rem;background:var(--green);transform:rotate(45deg);margin:0 .4rem 0 .15rem}
.dot{display:inline-block;width:.6rem;height:.6rem;border-radius:2px;border:1.5px solid;margin-right:.3rem;vertical-align:-.05em}
.ln{display:inline-block;width:1.3rem;border-top:1.5px solid var(--muted);margin-right:.3rem;vertical-align:middle}
.ln.dashed{border-top-style:dashed}
.deck-tooltip{transform:none!important;top:auto!important;left:auto!important;right:8px;bottom:36px}  /* map: info box in the empty south-east corner, never cut off */
[class*="st-key-panel_"]{background:#fff;border:1px solid var(--border);border-radius:6px;padding:.5rem .9rem .35rem;gap:.3rem}
.st-key-runway_head [data-testid="stButtonGroup"] button{min-height:1.9rem;padding:.1rem .7rem}
.hov{position:relative;white-space:nowrap;border-bottom:1px dotted var(--muted);cursor:help}
.hov .tip{display:none;position:absolute;left:50%;transform:translateX(-50%);top:calc(100% + 4px);z-index:20;width:max-content;
  max-width:22rem;white-space:normal;padding:.35rem .6rem;border-radius:6px;background:var(--text);color:#fff;font-size:.78rem;
  line-height:1.5;box-shadow:0 4px 12px rgba(16,24,40,.18)}
.hov:hover .tip{display:block}
/* product trace tree */
.tree{font-size:.88rem;line-height:1.55}
.tree details>summary{cursor:pointer;list-style-position:outside;margin-left:1rem}
.tree .kids{margin-left:.45rem;padding-left:.9rem;border-left:1px solid var(--border)}
.tree .leaf{margin-left:1rem}
.tree .ok{color:var(--green);font-weight:700;display:inline-block;width:1rem}
.tree .unk{color:var(--amber);font-weight:700;display:inline-block;width:1rem}
.tree .sub{color:var(--muted);font-size:.8rem}
.tree .mat{font-weight:600}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));background:#fff;border:1px solid var(--border);
  border-radius:6px;margin-top:.3rem}
.stat{padding:.6rem 1rem;border-left:1px solid var(--border);container-type:inline-size}
.stat:first-child{border-left:0}
.stat .k,.stat .s{font-size:.78rem;color:var(--muted)}
.stat .v{font-size:clamp(1.1rem,15cqi,1.85rem);font-weight:600;line-height:1.3;white-space:nowrap}
.sens{display:flex;height:1.6rem;border-radius:4px;overflow:hidden;margin:.4rem 0 .3rem;font-size:.78rem;font-weight:600}
.sens div{display:flex;align-items:center;padding:0 .5rem;white-space:nowrap;overflow:hidden}
.sens .c{background:#D0D5DD;color:var(--text)}
.sens .u{background:repeating-linear-gradient(135deg,#FEDF89 0 6px,#FEF0C7 6px 12px);color:#93370D}
ul.rec{margin:.2rem 0 .5rem}
ul.rows{list-style:none;padding:0;margin:0}
ul.rows li{font-size:.86rem;line-height:1.45;padding:.4rem 0;border-bottom:1px solid var(--border)}
ul.rows li:last-child{border-bottom:0}
table.t{width:100%;border-collapse:collapse;font-size:.85rem}
table.t th{color:var(--muted);font-weight:500;text-align:left;vertical-align:bottom;padding:.3rem .45rem;
  border-bottom:1px solid var(--border)}
table.t td{padding:.35rem .45rem;border-bottom:1px solid var(--border);white-space:nowrap}
table.t td.w,table.t.wrap td{white-space:normal}
table.t.wrap{table-layout:fixed}
table.t tr:last-child td{border-bottom:0}
table.t .n{text-align:right}
.quote{font-size:.86rem;line-height:1.5;border-left:2px solid var(--border);padding-left:.7rem;margin:.3rem 0 .5rem}
</style>"""

# ---------- state: what is selected (read before the sidebar is drawn, so its cards can show the result) ----------
st.set_page_config(page_title="TierN Risk", page_icon=":material/account_tree:", layout="wide")
st.html(CSS)
items = news()
by_id = {n["id"]: n for n in items}
scan = feed()
feed_by_id = {f["id"]: f for f in scan}
SOURCES = SOURCES_ALL if scan else [s for s in SOURCES_ALL if s != "Risk feed"]
for k, v in (("news", DEMO_NEWS), ("chat", []), ("src", "Demo news"), ("weeks", 4), ("seen", {})):
    st.session_state.setdefault(k, v)
if st.session_state.src not in SOURCES:
    st.session_state.src = "Demo news"
if scan and st.session_state.get("feed") not in feed_by_id:
    st.session_state.feed = next(iter(feed_by_id))


def item_weeks(i: str | None):
    """Outage length the feed item states (relevant items only), so the scenario matches the headline."""
    f = feed_by_id.get(i or "")
    return min(f["weeks"], 52) if f and f["relevant"] and f["weeks"] else None  # /analyze accepts 0 < weeks <= 52


def trigger_demo():
    st.session_state.update(news=DEMO_NEWS, custom="", src="Demo news", weeks=4)


def follow_feed():
    if st.session_state.get("src") == "Risk feed" and (w := item_weeks(st.session_state.get("feed"))):
        st.session_state.weeks = w


def pick(kind: str, i: str):
    st.session_state[kind] = i
    if kind == "feed" and (w := item_weeks(i)):
        st.session_state.weeks = w


def pick_weeks(w):
    st.session_state.weeks = w


def outcome(r: dict) -> tuple[str, str]:
    """The card's result line after an analysis: how many of our plants the event reaches (graph nodes, no new figure)."""
    if not r["event"]["relevant"]:
        return "No impact", "grey"
    n = sum(1 for x in (r.get("graph") or {}).get("nodes", []) if x["type"] == "plant" and x["affected"])
    return f"Affects {n} plant{'' if n == 1 else 's'}", "amber"


src = st.session_state.src
nid = st.session_state.news if src == "Demo news" else None
fid = st.session_state.feed if src == "Risk feed" else None
custom = str(st.session_state.get("custom") or "").strip() if src == "Paste text" else ""
own = item_weeks(fid)
options = sorted({*WEEKS, *([own] if own else [])})
if st.session_state.weeks not in options:
    st.session_state.weeks = 4
weeks = st.session_state.weeks
res, online, failed = None, False, None
if nid or fid or custom:
    try:
        res, online = analyze(nid, custom or None, weeks, fid)
    except Exception as e:  # never a blank crash on stage: say what failed and keep the sidebar usable
        failed = e
if res and (nid or fid):
    st.session_state.seen[nid or fid] = outcome(res)
ev = res["event"] if res else {}
llm = (ev.get("method") or ("keyword" if "no LLM" in ev.get("rationale", "") else "llm")).startswith("llm")
graph_src = {"neo4j": "graph: Neo4j", "csv": "graph: CSV files"}.get(((res or {}).get("graph") or {}).get("source"))
status = " · ".join(x for x in ("live API" if online else "offline mode",
                                ("read by AI" if llm else "read by keyword rules") if res else "", graph_src) if x)


def pick_card(kind: str, i: str, head: str, meta: str, tag: tuple[str, str]) -> None:
    """News card: headline, date, tag; after an analysis also the result. The whole card is one button."""
    seen = st.session_state.seen.get(i)
    on = i == (nid if kind == "news" else fid)
    with st.container(key=f"{'cardon' if on else 'card'}_{i}", gap=None):
        st.html(f'<div class="pick"><div class="h">{esc(head)}</div><div class="m">{lbl(*tag)}{esc(meta)}</div>'
                + (f'<div class="r {seen[1]}-t">→ {esc(seen[0])}</div>' if seen else "") + "</div>")
        st.button(head, key=f"pick_{i}", on_click=pick, args=(kind, i))


with st.sidebar:
    st.html('<div class="brand">TierN Risk</div><div class="note">Supply-chain early warning · synthetic demo data · '
            "e-mails are drafts, never sent</div>")
    st.segmented_control("Where from", SOURCES, label_visibility="collapsed", key="src", required=True, width="stretch",
                         on_change=follow_feed)
    if src == "Demo news":
        for i, n in by_id.items():
            pick_card("news", i, n["headline"].split(";")[0], day_month(n["date"]),
                      ("Test news – should be ignored", "grey") if i in FALSE_ALARMS else ("Real disruption", "red"))
    elif src == "Risk feed":
        for i, f in feed_by_id.items():
            pick_card("feed", i, f["headline"], " · ".join(x for x in (day_month(f["date"]), f.get("source")) if x),
                      ("Supply risk", "red") if f["relevant"] else ("No supply risk", "grey"))
    else:
        st.text_area("News text", key="custom", height=150,
                     placeholder="Paste a news article or headline, e.g. 'Fire at Rhine Crackers, output halted for six weeks'")
    st.button("Back to the demo event", on_click=trigger_demo, width="stretch", key="reset",
              help="Polyvest Petrochemicals stops for 4 weeks")
    with st.popover("How to read this page", icon=":material/help:", width="stretch"):
        st.markdown(GLOSSARY)
        st.caption(f"Technical status: {status}")

if res is None:
    if failed:
        st.error(f"Analysis failed for this input ({type(failed).__name__}: {failed}). Pick another item or go back to "
                 "the demo event.")
    else:
        intro("Paste a news text in the sidebar to analyse it.")
    st.stop()
NAMES |= {n["id"]: n["name"] for n in (res.get("graph") or {}).get("nodes", [])}

if custom:
    src_tag, src_date, src_head, src_body, url = "Your own text", "Your own text", custom, "", None
elif fid:
    f = feed_by_id[fid]
    src_date = day_month(f["date"])
    src_tag, src_head, src_body, url = f"{f.get('source') or 'Risk feed'} · {src_date}", f["headline"], "", f.get("url")
else:
    n = by_id[nid]
    src_date = day_month(n["date"])
    src_tag, src_head, src_body, url = f"{n['source']} · {src_date}", n["headline"], n["body"], None
gist = src_head if len(src_head) <= 200 else src_head[:200].rsplit(" ", 1)[0] + "…"


def event_bar(label: str, what: str, ok: bool = False) -> None:
    """What happened, in one line; the source and the headline are the hover text."""
    link = f' · <a href="{esc(url)}" target="_blank">open article</a>' if url else ""
    st.html(f'<div class="evbar{" ok" if ok else ""}" title="{esc(src_tag)}: {esc(src_head)}"><span class="lbl solid '
            f'{"grey" if ok else "red"}">{label}</span><span class="what">{what}</span>'
            f'<span class="src">{esc(src_date)}{link}</span></div>')


def answers(cards: list[tuple[str, str, str]], mail: bool = False) -> None:
    """The three answers side by side: (tone, question, html). Tone colours the card edge."""
    with st.container(horizontal=True, key="answers", gap="small"):
        for i, (tone, q, body) in enumerate(cards):
            with st.container(key=f"ans_{tone}_{i}", gap=None):
                st.html(f'<div class="ans"><div class="q">{esc(q)}</div>{body}</div>')
                if mail and i == len(cards) - 1:
                    if st.button("See supplier e-mails", key="see_mails", icon=":material/mail:"):
                        mail_dialog()


def emails_view(prefix: str) -> None:
    """One quote-request draft per supplier, editable, with a copy box. Drafts only: nothing is sent."""
    names = {x["supplier_id"]: x["name"] for x in res["alternatives"]}
    labels = [f"{names.get(m['supplier_id'], m['supplier_id'])} · "
              f"{', '.join(map(mname, m.get('materials') or [m['material']]))}" for m in res["emails"]]
    i = st.segmented_control("Supplier", list(range(len(labels))), format_func=labels.__getitem__, default=0,
                             required=True, key=f"{prefix}rfq{hash(tuple(labels))}", label_visibility="collapsed")
    m = res["emails"][i]  # widgets keyed by content: a new scenario replaces the draft instead of keeping stale text
    subject = st.text_input("Subject", m["subject"], key=f"{prefix}subj{i}{hash(m['subject'])}")
    mail = st.text_area("Body", m["body"], height=260, key=f"{prefix}body{i}{hash(m['body'])}")
    with st.popover("Copy", icon=":material/content_copy:"):
        st.code(f"Subject: {subject}\n\n{mail}", language=None, wrap_lines=True)


@st.dialog("Quote requests to suppliers (drafts, nothing is sent)", width="large")
def mail_dialog() -> None:
    emails_view("dlg_")


def evidence() -> None:
    c1, c2 = st.columns([1.15, 1], gap="medium")
    with c1.container(border=True, key="panel_source"):
        title("What the system read", "The news text, and how the supplier, materials and outage length were found in it")
        st.html(f'<div class="quote"><b>{esc(src_head)}</b>' + (f"<br>{esc(src_body)}" if src_body else "") + "</div>"
                f'<div class="note">Detection confidence {ev["confidence"]:.0%} · '
                f'{"read by AI (LLM)" if llm else "read by keyword rules (no AI)"}</div>'
                f'<div class="note">{esc(no_ids(ev["rationale"]))}</div>')
    if not ev["relevant"]:
        return
    sens = res.get("sensitivity") or {}
    if {"with_inferred_margin_eur", "verified_only_margin_eur"} <= sens.keys():
        with c2.container(border=True, key="panel_sensitivity"):
            title("Confirmed or not?", "Lost profit if we do nothing, split by how sure we are of the supply links")
            total, conf = sens["with_inferred_margin_eur"], sens["verified_only_margin_eur"]
            delta = sens.get("delta_margin_eur", 0)
            if total:  # bar widths only; the figures are the API's
                st.html(f'<div class="sens"><div class="c" style="width:{conf / total:.1%}"></div>'
                        f'<div class="u" style="width:{delta / total:.1%}"></div></div>'
                        f'<div class="legend"><span><span class="sw" style="background:#D0D5DD"></span>'
                        f'<b>€{conf:,}</b> on confirmed links</span><span><span class="sw" style="background:#FEDF89"></span>'
                        f'<b>€{delta:,}</b> ({sens.get("delta_meters", 0):,} m of pipe) only if unconfirmed links are real'
                        f'</span><span>Total €{total:,}</span></div>')
            links = {}  # "S11->S02 M_PE100" -> {"Polyvest Petrochemicals → Baltic Compounds": ["PE100 granulate", ...]}
            for x in sens.get("inferred_edges", []):
                try:
                    pair, mat = x.split(" ", 1)
                    a_, b_ = pair.split("->")
                    links.setdefault(f"{NAMES.get(a_, a_)} → {NAMES.get(b_, b_)}", []).append(mname(mat))
                except ValueError:
                    links.setdefault(x, [])
            if links:
                st.html('<ul class="rows">' + "".join(
                    f'<li>{lbl("Not confirmed", "amber")}{esc(k)}' + (f": {esc(', '.join(v))}" if v else "") + "</li>"
                    for k, v in links.items()) + "</ul>"
                    '<p class="note">Ask the supplier to confirm: if the link is real, the loss is the higher figure.</p>')
    with c2.container(border=True, key="panel_assumptions"):
        title("Assumptions", "What the calculation takes as given")
        st.html('<ul class="rows">' + "".join(f"<li>{esc(no_ids(x).replace(' (gen_data.py)', ''))}</li>"
                                              for x in res["assumptions"] if not x.startswith("Inferred")) + "</ul>")


def hits(products: list[str]) -> str:
    """HTML "can hit 5 of our 7 products"; hovering lists the products by name (ids from the API). A CSS hint, not a
    title attribute: browsers show those late or not at all."""
    tip = "<br>".join(esc(NAMES.get(p, p)) for p in products)
    return (f'<span class="hov">can hit {len(products)} of our {len(PRODUCTS)} products<span class="tip">{tip}</span></span>'
            if products else "")


def watchlist() -> None:
    """Weather and raw-material prices for the whole network, shown with or without a news event (GET /signals).
    With a supply event, the items that concern it are marked and the polymer example prices follow."""
    w = watch()
    nodes = [n for n in (res.get("graph") or {}).get("nodes", []) if n.get("affected")] if ev["relevant"] else []
    sites = {n["id"] for n in nodes if n.get("type") in ("supplier", "plant")}
    mats = {n["id"] for n in nodes if n.get("type") == "material"} | set(ev.get("materials") or []) if ev["relevant"] else set()
    ours = lbl("This outage", "red")
    with st.container(border=True, key="panel_watchlist"):
        title("Watchlist: weather and raw-material prices across our whole network",
              "Checked all the time, with or without news: 7-day forecast (Open-Meteo) at every site, monthly World Bank "
              "prices." + (" “This outage” = concerns this news." if ev["relevant"] else ""))
        if not w:
            st.html('<p class="note">Watchlist not available: the API does not answer GET /signals (restart run.sh).</p>')
            return
        c1, c2 = st.columns(2, gap="medium")
        lines = []
        for a in (x for x in w.get("weather") or [] if isinstance(x, dict) and x.get("alert")):
            kind, _, detail = str(a["alert"]).removeprefix("ILLUSTRATIVE ").partition(": ")
            detail = re.sub(r" on \d{4}-\d{2}-\d{2}| \(threshold [^)]*\)", "", detail)
            role = ROLE.get(a["tier"], "supplier") if a.get("tier") else "our plant"
            tag = {"illustrative": lbl("Example"), "offline": lbl("Cached forecast")}.get(a.get("source"), lbl("Forecast"))
            effect = hits(a.get("products") or []) or "no product affected (alternative supplier only)"
            lines.append(f'<li>{ours if a.get("site_id") in sites else ""}{tag}<b>{esc(kind[:1].upper() + kind[1:])}</b> '
                         f'at {esc(a.get("name", ""))} ({role}), {esc(re.sub(r" \d{4}$", "", day_month(a.get("date"))))}'
                         f'<div class="note">{esc(detail)} · {effect}</div></li>')
        c1.html('<div class="ttl">Weather</div>' + ('<ul class="rows">' + "".join(lines) + "</ul>" if lines else
                '<p class="note">No storm, flood, heavy rain or heat warning at any of our sites in the next 7 days.</p>'))
        units = {"$/bbl": "/bbl", "$/mmbtu": "/MMBtu"}
        lines = []
        for m in (x for x in w.get("market") or [] if isinstance(x, dict)):
            try:
                month = datetime.strptime(str(m.get("month")), "%Y-%m").strftime("%b %Y")
            except ValueError:
                month = str(m.get("month", ""))
            price = f"${m['price']:,.2f}{units.get(m.get('unit'), ' ' + str(m.get('unit', '')))}" if isinstance(m.get("price"), (int, float)) else ""
            moves = [f"{c:+g}% in {n} months" for c, n in ((m.get("change_3m_pct"), 3), (m.get("change_12m_pct"), 12))
                     if isinstance(c, (int, float))]
            names = [NAMES[x].split()[0] for x in m.get("drives") or [] if x in NAMES]  # "PE100 granulate" -> "PE100"
            effect = " · ".join(x for x in ((f"Drives {esc(', '.join(names))}" if names else ""), hits(m.get("products") or [])) if x)
            mine = ours if mats & set(m.get("drives") or []) else ""
            lines.append(f'<li>{mine}{lbl("Price jump", "amber") if m.get("alert") else ""}'
                         f'<b>{esc(str(m.get("commodity", "")))}</b>: '
                         f'{esc(" · ".join(x for x in [price + (f" ({month})" if month else "")] + moves if x))}'
                         f'<div class="note">{effect}</div></li>')
        polymers = [f"{mname(str(p.get('material', ''))).split()[0]} €{p['price_eur_t']:,.0f}/t ({p['change_pct']:+g}%)"
                    for p in res.get("prices") or [] if isinstance(p, dict)
                    and isinstance(p.get("price_eur_t"), (int, float)) and isinstance(p.get("change_pct"), (int, float))]
        c2.html('<div class="ttl">Raw-material prices (World Bank, real data)</div>'
                + ('<ul class="rows">' + "".join(lines) + "</ul>" if lines else '<p class="note">No World Bank data.</p>')
                + (f'<p class="note">{lbl("Example data")}Polymer prices: {esc(" · ".join(polymers))}, '
                   "synthetic, not in the loss</p>" if polymers else ""))


def signals() -> None:
    watchlist()
    if scan:
        flagged = [f for f in scan if f["relevant"]]
        with st.expander(f"Risk feed: {len(flagged)} of {len(scan)} scanned news items are a supply risk"):
            grid(["Risk?", "Date", "Headline", "Our supplier", "Materials", "Weeks", "Confidence"],
                 [["Supply risk" if f["relevant"] else "No", day_month(f["date"]), f["headline"],
                   NAMES.get(f.get("supplier_id") or "", f.get("supplier_id") or ""),
                   ", ".join(mname(m) for m in (f.get("material") or "").split(",") if m),
                   f"{f['weeks']:g}" if f["relevant"] and isinstance(f.get("weeks"), (int, float)) else "",
                   f"{f['confidence']:.0%}" if isinstance(f.get("confidence"), (int, float)) else ""] for f in scan],
                 num=5, widths=["11%", "12%", "33%", "15%", "13%", "7%", "9%"])


def tree(t: dict, down: str | None, hit: set) -> str:
    """The product's supply chain as an indented tree: pipe → material → who delivers it → who supplies them → source.
    ✓ confirmed link, ? not confirmed. Each row: role, share, evidence (all from /trace)."""
    def row(x: dict, mat: str) -> str:
        mark = '<span class="ok" title="confirmed">✓</span>' if x["verified"] else '<span class="unk" title="not confirmed">?</span>'
        state = lbl("Stopped", "red") if x["src"] == down else lbl("Hit", "amber") if x["src"] in hit else ""
        what = f" {esc(x['material_name'])}," if x["material"] != mat else ""
        return (f'{mark}{state}{esc(x["src_name"])} <span class="role">{esc(ROLE.get(x["tier"], "supplier"))}</span>'
                f'<span class="sub">{what} {x["share"]:.0%} of what {esc(x["dst_name"])} gets · {esc(x["evidence"])}</span>')
    out = [f'<div class="tree"><details open><summary><b>{esc(t["name"])}</b> <span class="sub">made at '
           f'{esc(t["plant_name"])}</span></summary><div class="kids">']
    for m in t["materials"]:
        out.append(f'<details open><summary><span class="mat">{esc(m["name"])}</span> <span class="sub">{esc(m["category"])} · '
                   f'{m["kg_per_m"]:g} kg per metre of pipe</span></summary><div class="kids">')
        links, stack = m["links"], []
        for i, x in enumerate(links):
            while stack and stack[-1] >= x["depth"]:
                out.append("</div></details>")
                stack.pop()
            if i + 1 < len(links) and links[i + 1]["depth"] > x["depth"]:
                out.append(f'<details open><summary>{row(x, m["material"])}</summary><div class="kids">')
                stack.append(x["depth"])
            else:
                out.append(f'<div class="leaf">{row(x, m["material"])}</div>')
        out += ["</div></details>"] * len(stack) + ["</div></details>"]
    return "".join(out + ["</div></details></div>"])


def trace_tab() -> None:
    if not PRODUCTS:
        st.html('<p class="note">Product data is not available.</p>')
        return
    lost = ((res.get("sim_no_mitigation") or {}).get("affected_products")) or []
    default = next((p["product"] for p in lost if p["product"] in PRODUCTS), PRODUCTS[0])
    pid = st.selectbox("Pick one of our products", PRODUCTS, index=PRODUCTS.index(default), key=f"trace_{default}",
                       format_func=lambda i: NAMES.get(i, i))
    t = trace(pid)
    g = res.get("graph") or {}
    hit_edges = {(e["src"], e["dst"], e["material"]) for e in g.get("edges", []) if e["affected"]}
    hit_nodes = {n["id"] for n in g.get("nodes", []) if n["affected"]}
    down = ev["company_id"] if ev["relevant"] else None
    links = [x for m in t["materials"] for x in m["links"]]
    tiers = {}
    for x in links:
        tiers.setdefault(x["tier"], set()).add(x["src_name"])
    unconfirmed = {(x["src"], x["dst"], x["material"]) for x in links if not x["verified"]}
    count = {1: "of our suppliers", 2: "of their suppliers", 3: "raw material sources"}
    behind = and_list([f"{len(tiers[k])} {count.get(k, 'suppliers')}" for k in sorted(tiers)])
    line = (f"<b>{esc(t['name'])}</b> is made at {esc(t['plant_name'])} from {len(t['materials'])} materials. "
            f"Behind it: {esc(behind)}"
            + (f"; {len(unconfirmed)} supply links are not confirmed." if unconfirmed else "."))
    if down and any((x["src"], x["dst"], x["material"]) in hit_edges or x["src"] == down for x in links):
        line += f'<br>{lbl("At risk now", "red")}It depends on {esc(ev["company_name"])}, which is down.'
    elif down:
        line += f'<br>{lbl("Not hit", "green")}The current event does not reach this product.'
    st.html(f'<div class="note" style="font-size:.88rem;color:var(--text)">{line}</div>')
    st.html(tree(t, down, hit_nodes))
    nodes = {t["plant"]: {"id": t["plant"], "name": t["plant_name"], "type": "plant", "tier": None,
                          "affected": t["plant"] in hit_nodes},
             t["product"]: {"id": t["product"], "name": t["name"], "type": "product", "tier": None, "affected": False}}
    edges = {(t["plant"], t["product"]): {"src": t["plant"], "dst": t["product"], "material": t["materials"][0]["material"],
                                          "share": None, "verified": True, "affected": False, "evidence": "bill of materials"}}
    for m in t["materials"]:
        nodes[m["material"]] = {"id": m["material"], "name": m["name"], "type": "material", "tier": None,
                                "category": m["category"], "affected": False}
        edges[(m["material"], t["product"])] = {"src": m["material"], "dst": t["product"], "material": m["material"],
                                                "share": None, "verified": True, "affected": False, "evidence": "bill of materials"}
        for x in m["links"]:
            nodes[x["src"]] = {"id": x["src"], "name": x["src_name"], "type": "supplier", "tier": x["tier"],
                               "affected": x["src"] in hit_nodes}
            edges[(x["src"], x["dst"], x["material"])] = {
                "src": x["src"], "dst": x["dst"], "material": x["material"], "share": x["share"], "verified": x["verified"],
                "affected": (x["src"], x["dst"], x["material"]) in hit_edges, "evidence": x["evidence"]}
    with st.expander("Show as a network"):
        st.graphviz_chart(dot({"nodes": list(nodes.values()), "edges": list(edges.values())}, down or "", {}),
                          width="stretch", height=420)
        legend(alternative=False)
    with st.expander("All supply links as a table"):
        for m in t["materials"]:
            st.html(f'<div class="ttl" style="margin-top:.4rem">{esc(m["name"])} '
                    f'<span class="note">{esc(m["category"])} · {m["kg_per_m"]:g} kg per metre of pipe</span></div>')
            grid(["Supplier", "Role", "Delivers to", "Share", "Link", "Source"],
                 [["   " * (x["depth"] - 1) + ("↳ " if x["depth"] > 1 else "") + x["src_name"]
                   + (" (down now)" if x["src"] == down else ""),
                   ROLE.get(x["tier"], "supplier"), x["dst_name"] + (f" ({x['material_name']})" if x["material"] != m["material"] else ""),
                   f"{x['share']:.0%}",
                   "confirmed" if x["verified"] else "not confirmed", x["evidence"]] for x in m["links"]], num=99)


def ask() -> None:
    intro("Ask in plain English about a supplier, a material or a product. Answers use only our data and the "
          "simulation; anything outside it is answered with \"unknown\".")
    with st.container(horizontal=True):
        clicked = [q for i, q in enumerate(EXAMPLES) if st.button(q, key=f"example{i}", width="content")]
    for role, text, evid in st.session_state.chat:
        with st.chat_message(role, avatar=":material/person:" if role == "user" else ":material/analytics:"):
            st.write(no_ids(text))
            if evid:
                with st.expander("Where the figures come from (technical)"):
                    st.caption("; ".join(evid))
    q = st.chat_input("Ask about a supplier, material or product…") or (clicked[0] if clicked else None)
    if q:
        ans = call("/chat", {"question": q})[0]
        st.session_state.chat += [("user", q, []), ("assistant", ans["answer"], ans.get("evidence", []))]
        st.rerun()


# ---------- no impact: grey event line, three green answers, the reason ----------
if not ev["relevant"]:
    event_bar("No impact", f"<b>{esc(gist)}</b>", ok=True)
    why_not = FALSE_ALARMS.get(nid or "", no_ids(ev["rationale"]))
    st.html(f'<div class="why">{lbl("Test news", "grey") if nid in FALSE_ALARMS else ""}{esc(why_not)}</div>')
    answers([("green", "When do we run out?", '<div class="v green-t">No shortage</div>'
                                              '<div class="s">No supply risk for our network</div>'),
             ("green", "What do we lose?", '<div class="v green-t">Nothing</div><div class="s">No pipe lost</div>'),
             ("green", "What should we do?", '<div class="v green-t">Nothing</div>'
                                             '<div class="s">No order and no e-mail needed</div>')])
    t_ev, t_sig, t_tr, t_ask = st.tabs(["Why no alert", "Signals", "Trace a product", "Ask a question"])
    with t_ev:
        evidence()
    with t_sig:
        signals()
    with t_tr:
        trace_tab()
    with t_ask:
        ask()
    st.stop()

a, b = res["sim_no_mitigation"], res["sim_mitigated"]
alts = res["alternatives"]
alt_name = {x["supplier_id"]: x["name"] for x in alts}

# ---------- 1. event bar ----------
hit = next((n for n in res["graph"]["nodes"] if n["id"] == ev["company_id"]), {})
where = f" in {esc(ev['location'])}" if ev.get("location") else ""
role = f' <span class="role">{esc(ROLE.get(hit["tier"], "supplier"))}</span>' if hit.get("tier") else ""
mats = and_list([mshort(m) for m in ev["materials"]]) or "its materials"
event_bar("Disruption", f"<b>{esc(ev['company_name'])}</b>{role}{where}: no {esc(mats)} for {ev['weeks']:g} weeks")

# ---------- outage length: one card per scenario, loss without action → with action ----------
table_rows = {(float(r["weeks"]), bool(r["mitigation"])): r for r in res.get("scenario_table") or []}


def loss_pair(w) -> tuple:
    """(lost profit without action, with action) for an outage of w weeks, straight from the API."""
    if w == weeks:
        return a["total_lost_margin_eur"], b["total_lost_margin_eur"]
    if (float(w), False) in table_rows and (float(w), True) in table_rows:
        return table_rows[(float(w), False)]["total_lost_margin_eur"], table_rows[(float(w), True)]["total_lost_margin_eur"]
    if w == own:  # the feed item's own length is not in scenario_table: the same /analyze call as when it is selected
        other = analyze(nid, custom or None, w, fid)[0]
        return other["sim_no_mitigation"]["total_lost_margin_eur"], other["sim_mitigated"]["total_lost_margin_eur"]
    return None, None


def eur(v, tone: str) -> str:
    return f'<span class="{tone if v else "green"}-t">€{v:,}</span>' if isinstance(v, (int, float)) else "—"


with st.container(horizontal=True, key="durations", gap="small"):
    st.html(f'<div class="durlbl">If the outage lasts<div class="note">lost profit: <span class="red-t">no action</span> → '
            f'<span class="green-t">with action</span></div></div>', width="content")
    for w in options:
        x, y = loss_pair(w)
        with st.container(key=f"{'wkon' if w == weeks else 'wk'}_{w:g}", gap=None):
            st.html(f'<div class="dur"><div class="k">{w:g} weeks'
                    + ('<span class="own">· as in the news</span>' if w == ev["weeks"] else "") + "</div>"
                    f'<div class="v">{eur(x, "red")} → {eur(y, "green")}</div></div>')
            st.button(f"{w:g} weeks", key=f"dur_{w:g}", on_click=pick_weeks, args=(w,))

# ---------- 2. three answers: when, how much, what to do ----------
if a["first_shortage_day"]:
    k, d = min(a["first_shortage_day"].items(), key=lambda x: x[1])
    plant, mat = k.split("/", 1)
    later = f"day {min(b['first_shortage_day'].values())}" if b["first_shortage_day"] else "no shortage"
    when = ("red", f'<div class="v red-t">Day {d}</div><div class="s">{esc(NAMES.get(plant, plant))} · {esc(mshort(mat))} '
                   f'runs out</div><div class="s2">With action: {later}</div>')
else:
    breach = a["first_safety_stock_breach_day"]
    low = (f'<div class="s2 amber-t">{esc(NAMES.get(min(breach, key=breach.get).split("/")[0], ""))} below safety stock '
           f'from day {min(breach.values())}</div>' if breach else "")
    when = ("green", f'<div class="v green-t">No shortage</div><div class="s">Stock covers the {weeks:g} weeks</div>{low}')
loss = a["total_lost_margin_eur"]
lose = ("red" if loss else "green",
        f'<div class="v {"red" if loss else "green"}-t">€{loss:,}</div><div class="s">lost profit if we do nothing</div>'
        f'<div class="s2">' + (f"{a['total_lost_meters']:,} m of pipe we can't make" if a["total_lost_meters"] else "No pipe lost")
        + "</div>")
used = []  # suppliers the API's with-action plan buys from, soonest first (alternatives are sorted by ready day)
for x in alts:
    if x["supplier_id"] not in used and any(v.endswith(f"<-{x['supplier_id']}") for v in b.get("mitigation_volumes_t") or {}):
        used.append(x["supplier_id"])
risky = {x["supplier_id"] for x in alts if x["upstream_risk"]}
who = " + ".join(esc(alt_name[s]) + (lbl("also hit", "amber") if s in risky else "") for s in used[:2])
who += f" + {len(used) - 2} more" if len(used) > 2 else ""
rec = res.get("recommendation") or ""
saved = re.search(r"\(€([\d,]+) avoided\)", rec)
extra = b["mitigation_extra_cost_eur"]
if used and loss:
    do = ("green", f'<div class="v"><s>€{loss:,}</s> → <span class="green-t">€{b["total_lost_margin_eur"]:,}</span></div>'
                   f'<div class="a">Order from {who}</div><div class="s2">€{extra:,} extra cost'
                   + (f" · saves €{saved.group(1)}" if saved else "") + "</div>")
elif used:
    kept = not b["first_safety_stock_breach_day"]
    do = ("green", f'<div class="v green-t">Top up stock</div><div class="a">Order from {who}</div>'
                   f'<div class="s2">€{extra:,} extra cost' + (" · keeps the safety stock" if kept else "") + "</div>")
elif loss:
    do = ("red", '<div class="v red-t">No one in time</div><div class="a">No alternative supplier can step in</div>'
                 '<div class="s2">Watch stock levels</div>')
else:
    do = ("green", '<div class="v green-t">Nothing</div><div class="s">No order needed</div>')
answers([(when[0], "When do we run out?", when[1]), (lose[0], "What do we lose?", lose[1]),
         (do[0], "What should we do?", do[1])], mail=bool(res["emails"]))


# ---------- 3. stock runway: one row per affected plant + material ----------
def runway(mode: str):
    """Days from today. Green: stock lasts, amber: below safety stock, red: shortage, grey band: supply missing at the
    plant, diamond: the emergency order arrives (with action). Days from the API; band and red end: CONTRACT rule."""
    sim = b if mode == WITH_ACTION else a
    w = sim["weeks"]
    gap = {}  # plant/material -> (first day, end) of missing supply: [onset, onset + weeks*7) of each path (CONTRACT)
    for p in sim["affected_paths"]:
        k, on = f"{p['plant']}/{p['material']}", p["onset_day"]
        s, e = gap.get(k, (on, on + w * 7))
        gap[k] = (min(s, on), max(e, on + w * 7))
    series = sim.get("stock_t_by_day") or {}
    horizon = max((len(v) for v in series.values()), default=int(w * 7) + 61) - 1
    end = min(horizon, max([e for _, e in gap.values()] + [w * 7]) + 10)
    order = sorted(a["inventory_coverage_days"], key=lambda k: (a["first_shortage_day"].get(k, 10**6), pair_label(k)))
    top = f"{ev['company_name']} stops"
    rows = [top] + [pair_label(k) for k in order]
    band = [{"row": top, "x": 0, "x2": w * 7, "tip": f"{ev['company_name']} delivers nothing for {w:g} weeks"}]
    band += [{"row": pair_label(k), "x": s, "x2": e, "tip": "Supply missing at our plant"} for k, (s, e) in gap.items()
             if k in a["inventory_coverage_days"]]
    arrive = {}  # material -> (ready day, supplier) of the first emergency order the API's plan uses
    for x in alts if mode == WITH_ACTION else []:
        if f"{x['material']}<-{x['supplier_id']}" in (b.get("mitigation_volumes_t") or {}):
            arrive.setdefault(x["material"], (x["ready_in_days"], x["name"]))
    seg, status, marks = [], [{"row": top, "text": f"{w:g} weeks", "kind": "gap"}], []
    for k in order:
        r, fs, sb = pair_label(k), sim["first_shortage_day"].get(k), sim["first_safety_stock_breach_day"].get(k)
        stop = fs if fs is not None else end
        if sb is not None and sb < stop:
            seg += [{"row": r, "x": 0, "x2": sb, "kind": LASTS, "tip": f"{r}: above safety stock until day {sb}"},
                    {"row": r, "x": sb, "x2": stop, "kind": LOW, "tip": f"{r}: below safety stock from day {sb}"}]
        else:
            seg.append({"row": r, "x": 0, "x2": stop, "kind": LASTS,
                        "tip": f"{r}: stock lasts until day {fs}" if fs is not None else f"{r}: stock lasts through the outage"})
        if fs is not None:
            seg.append({"row": r, "x": fs, "x2": max(gap.get(k, (0, fs + 1))[1], fs + 1), "kind": SHORT,
                        "tip": f"{r}: runs out on day {fs}"})
            status.append({"row": r, "text": f"runs out day {fs}", "kind": SHORT})
        else:
            status.append({"row": r, "text": "covered", "kind": LASTS})
        if k.split("/", 1)[1] in arrive:
            day, name = arrive[k.split("/", 1)[1]]
            if day <= end:
                marks.append({"row": r, "x": day, "tip": f"{name}: order arrives on day {day}"})
    y = alt.Y("row:N", sort=rows, title=None, axis=alt.Axis(labelLimit=280, labelFontSize=12, labelColor=TEXT, domain=False,
                                                           ticks=False, labelPadding=8, grid=False))
    x = alt.X("x:Q", title=None, scale=alt.Scale(domain=[0, end], nice=False, clamp=True),
              axis=alt.Axis(values=list(range(0, int(end) + 1, 7)), grid=True, titlePadding=4, titleFontSize=11,
                            labelExpr="datum.value == 0 ? 'today' : datum.value"))
    layers = [alt.Chart(pd.DataFrame(band)).mark_bar(size=22, color=GAP, cornerRadius=2).encode(
                  y=y, x=x, x2="x2:Q", tooltip=alt.Tooltip("tip:N", title=None)),
              alt.Chart(pd.DataFrame(seg)).mark_bar(size=10, cornerRadius=2).encode(
                  y=y, x=x, x2="x2:Q", tooltip=alt.Tooltip("tip:N", title=None),
                  color=alt.Color("kind:N", legend=None, scale=alt.Scale(domain=list(FILL), range=list(FILL.values()))))]
    if marks:
        layers.append(alt.Chart(pd.DataFrame(marks)).mark_point(shape="diamond", filled=True, size=170, color=GREEN,
                                                                stroke="white", strokeWidth=1.5, opacity=1).encode(
            y=y, x=x, tooltip=alt.Tooltip("tip:N", title=None)))
    layers.append(alt.Chart(pd.DataFrame(status)).mark_text(align="left", dx=8, fontSize=12, fontWeight=600).encode(
        y=y, x=alt.datum(end), text="text:N",
        color=alt.Color("kind:N", legend=None, scale=alt.Scale(domain=[LASTS, SHORT, "gap"], range=[GREEN, RED, MUTED]))))
    return styled(alt.layer(*layers).resolve_scale(color="independent")
                  .properties(height={"step": 26}, padding={"left": 4, "right": 110, "top": 4, "bottom": 4}))


with st.container(key="panel_runway"):
    with st.container(horizontal=True, vertical_alignment="center", gap="medium", key="runway_head"):
        st.html('<span class="ttl">Stock runway</span> <span class="note">days from today</span>', width="content")
        mode = st.segmented_control("Plan", [NO_ACTION, WITH_ACTION], default=NO_ACTION, required=True, key="mode",
                                    label_visibility="collapsed")
        st.html('<span class="legend">'
                f'<span><span class="sw" style="background:{FILL[LASTS]}"></span>stock lasts</span>'
                f'<span><span class="sw" style="background:{FILL[LOW]}"></span>below safety stock</span>'
                f'<span><span class="sw" style="background:{FILL[SHORT]}"></span>shortage</span>'
                f'<span><span class="sw band" style="background:{GAP}"></span>supply missing</span>'
                '<span><span class="dia"></span>order arrives</span></span>', width="stretch")
    if a["inventory_coverage_days"]:
        st.altair_chart(runway(mode), width="stretch")
    else:
        st.html('<p class="note">No plant stock is affected.</p>')


# ---------- 4. supply chain: the affected path only, the full network on demand ----------
def site_map():
    """Suppliers and plants on a map. Hover a circle: the site, its role and what this event does there (sim, graph,
    alternatives and weather from the API, nothing computed)."""
    import pydeck as pdk  # ships with Streamlit (st.map draws with it too)
    lines = {}
    for k in a["inventory_coverage_days"]:  # plant: when each material runs out, no action
        p, m = k.split("/")
        d = a["first_shortage_day"].get(k)
        lines.setdefault(p, []).append(f"{mshort(m)}: runs out on day {d} if we do nothing" if d is not None
                                       else f"{mshort(m)}: stock lasts")
    passes, kind = {}, {n["id"]: n["type"] for n in res["graph"]["nodes"]}
    for e in res["graph"]["edges"]:
        if e["affected"] and kind.get(e["src"]) == "supplier" and e["dst"] in NAMES:
            passes.setdefault(e["src"], {}).setdefault(NAMES[e["dst"]], []).append(mshort(e["material"]))
    for s, to in passes.items():
        lines.setdefault(s, []).append("Passes it on: " + "; ".join(f"{and_list(list(dict.fromkeys(m)))} to {d}"
                                                                    for d, m in to.items()))
    steps = {}
    for x in alts:
        steps.setdefault(x["supplier_id"], []).append(f"{mshort(x['material'])} in {x['ready_in_days']} days")
    for i, s in steps.items():
        lines.setdefault(i, []).append("Can step in: " + ", ".join(s))
    for x in res.get("weather") or []:
        tag = " (illustrative)" if x.get("source") == "illustrative" else ""
        lines.setdefault(x["supplier_id"], []).append(f"Weather: {x['alert']} · {day_month(x.get('date'))}{tag}")
    rows = []
    for n in res["graph"]["nodes"]:
        if n.get("lat") is None:
            continue
        i = n["id"]
        if i == ev["company_id"]:
            c, head = RED, [f"STOPPED for {a['weeks']:g} weeks", f"News: {gist}"]
        elif n["affected"]:
            c, head = AMBER, [f"Hit by the {ev['company_name']} outage"]
        else:
            c, head = (GREEN if i in steps else "#9CA3AF"), ["Not affected by this event"]
        rows.append({"lat": n["lat"], "lon": n["lon"], "z": [RED, AMBER, GREEN].index(c) if c in (RED, AMBER, GREEN) else 3,
                     "rgb": [int(c[j:j + 2], 16) for j in (1, 3, 5)],
                     "name": n["name"], "role": kind_of(n), "body": "\n".join(head + lines.get(i, []))})
    pts = pd.DataFrame(rows).sort_values("z", ascending=False)  # red drawn last, on top
    layer = pdk.Layer("ScatterplotLayer", pts, get_position=["lon", "lat"], get_fill_color="rgb", get_radius=25000,
                      radius_min_pixels=6, radius_max_pixels=16, stroked=True, get_line_color=[255, 255, 255],
                      line_width_min_pixels=1.5, pickable=True, auto_highlight=True)
    tip = {"html": "<b>{name}</b> · {role}<br/>{body}",  # Streamlit escapes the values; pre-line keeps the line breaks
           "style": {"backgroundColor": "#fff", "color": TEXT, "fontSize": "12px", "maxWidth": "340px", "whiteSpace": "pre-line",
                     "border": "1px solid #D0D5DD", "borderRadius": "6px", "padding": "6px 8px"}}
    merc = [math.degrees(math.log(math.tan(math.pi / 4 + math.radians(x) / 2))) for x in (pts["lat"].min(), pts["lat"].max())]
    zoom = math.log2(360 / 512 * min(340 / max(merc[1] - merc[0], 1), 400 / max(pts["lon"].max() - pts["lon"].min(), 1)))
    view = pdk.ViewState(longitude=(pts["lon"].min() + pts["lon"].max()) / 2, zoom=zoom,  # every site in a 420 px map
                         latitude=math.degrees(2 * math.atan(math.exp(math.radians(sum(merc) / 2))) - math.pi / 2))
    st.pydeck_chart(pdk.Deck(layers=[layer], initial_view_state=view,
                             map_provider="carto", map_style=pdk.map_styles.CARTO_LIGHT, tooltip=tip), height=420)


def chain() -> str:
    """Graphviz DOT of the affected chains (sim affected_paths), left to right: stopped supplier → … → our plants →
    the pipe each plant loses (red) or keeps making (green). Dashed arrow + "not confirmed": an inferred link."""
    down, hops = ev["company_id"], {}
    for p in a["affected_paths"]:
        for s, d in zip(p["chain"], p["chain"][1:]):
            hops.setdefault((s, d), [])
    for e in res["graph"]["edges"]:
        if (e["src"], e["dst"]) in hops and e["affected"]:
            hops[(e["src"], e["dst"])].append(e)
    node = {n["id"]: n for n in res["graph"]["nodes"]}
    out = ['digraph { rankdir=LR; bgcolor="transparent"; nodesep=0.12; ranksep=0.4; pad=0.03;',
           f'node [shape=box, style="rounded,filled", fontname="{GV_FONT}", fontsize=14, penwidth=1.5, margin="0.1,0.04"];',
           f'edge [fontname="{GV_FONT}", fontsize=11, arrowsize=0.6, penwidth=1.5];']
    ids = list(dict.fromkeys(i for s, d in hops for i in (s, d)))
    for i in ids:
        n = node.get(i, {"name": NAMES.get(i, i), "type": "supplier", "tier": None})
        sub = ('<FONT POINT-SIZE="11" COLOR="#B42318"><B>STOPPED</B></FONT>' if i == down
               else f'<FONT POINT-SIZE="11" COLOR="{MUTED}">{esc(kind_of(n) if n.get("type") != "supplier" or n.get("tier") else "supplier")}</FONT>')
        c = RED if i == down else AMBER
        out.append(f'"{i}" [label=<{esc(n["name"])}<BR/>{sub}>, color="{c}", fillcolor="{TINT[c]}", '
                   f'tooltip="{esc(n["name"])}"];')
    for (s, d), es in hops.items():
        sure = all(e["verified"] for e in es)
        tip = "; ".join(f"{mname(e['material'])}" + (f" {e['share']:.0%}" if e["share"] is not None else "")
                        + f" ({e.get('evidence', '')})" for e in es).replace('"', "'")
        out.append(f'"{s}" -> "{d}" [color="{AMBER}", style={"solid" if sure else "dashed"}, tooltip="{tip}"'
                   + ("" if sure else f', label=<<FONT COLOR="{AMBER}" POINT-SIZE="11">not confirmed</FONT>>') + "];")
    lost = {}
    for p in a["affected_products"]:
        lost.setdefault(p["plant"], []).append(p["product"])
    kept = {}  # affected products (graph) that lose no output
    for e in res["graph"]["edges"]:
        if e["src"] in ids and node.get(e["src"], {}).get("type") == "plant" and node.get(e["dst"], {}).get("type") == "product" \
                and e["affected"] and e["dst"] not in lost.get(e["src"], []):
            kept.setdefault(e["src"], []).append(e["dst"])
    for plant in (i for i in ids if node.get(i, {}).get("type") == "plant"):
        for tag, prods, c, note in (("lost", lost.get(plant, []), RED, "pipe we can't make"),
                                    ("kept", [] if lost.get(plant) else list(dict.fromkeys(kept.get(plant, []))),
                                     GREEN, "no pipe lost")):
            if prods:
                names = "<BR/>".join(esc(NAMES.get(p, p)) for p in prods)
                out.append(f'"{tag}_{plant}" [label=<{names}<BR/><FONT POINT-SIZE="11" COLOR="{c}"><B>{note}</B></FONT>>, '
                           f'color="{c}", fillcolor="{TINT[c]}", tooltip="{note}"];')
                out.append(f'"{plant}" -> "{tag}_{plant}" [color="{c}"];')
    return "\n".join(out + ["}"])


with st.container(key="panel_chain"):
    st.html('<div class="sec"><span class="ttl">Supply chain: where it hits us</span><span class="legend">'
            f'<span><span class="dot" style="border-color:{RED};background:{TINT[RED]}"></span>stopped / pipe we can\'t make</span>'
            f'<span><span class="dot" style="border-color:{AMBER};background:{TINT[AMBER]}"></span>hit by the outage</span>'
            f'<span><span class="dot" style="border-color:{GREEN};background:{TINT[GREEN]}"></span>no pipe lost</span>'
            '<span><span class="ln dashed"></span>not confirmed</span></span></div>')
    if a["affected_paths"]:
        st.graphviz_chart(chain(), width="content")  # natural size, shrunk to the panel width (CSS)
    else:
        st.html('<p class="note">The outage does not reach our plants.</p>')
    with st.expander("Show full network"):
        with st.container(horizontal=True, vertical_alignment="center"):
            focus = st.toggle("Only the affected chain", value=True,
                              help="Off: also show the suppliers, plants and products the event does not reach")
            st.space("stretch")
            view = st.segmented_control("View", ["Diagram", "Map"], default="Diagram", required=True,
                                        label_visibility="collapsed", key="net_view")
        if view == "Map":
            site_map()
        else:
            st.graphviz_chart(dot(res["graph"], ev["company_id"], alt_name, focus), width="stretch", height=480)
        legend(hover="Hover a circle for what the event does there." if view == "Map" else None)


with st.expander("Details: the figures behind the runway and the outage lengths", key="details"):
    st.html(stats([
        ("Stock runs out on", first_day(a["first_shortage_day"]), f"with action: {first_day(b['first_shortage_day'])}"),
        ("Pipe we can't make", f"{a['total_lost_meters']:,} m", f"with action: {b['total_lost_meters']:,} m"),
        ("Lost profit", f"€{a['total_lost_margin_eur']:,}", f"with action: €{b['total_lost_margin_eur']:,}"),
        ("Extra cost of the action", f"€{b['mitigation_extra_cost_eur']:,}", "paid above our usual price")]))
    c1, c2 = st.columns(2, gap="medium")
    if a.get("stock_t_by_day"):
        with c1.container(border=True, key="panel_stockline"):
            title("How long our stock lasts", "Tonnes in stock, day by day. At 0 the plant cannot make all its pipe.")
            pair = st.selectbox("Plant and material", list(a["stock_t_by_day"]), format_func=pair_label)
            line = pd.DataFrame([{"day": d, "stock_t": v, "scenario": s}
                                 for s, sim in ((NO_ACTION, a), (WITH_ACTION, b))
                                 for d, v in enumerate(sim.get("stock_t_by_day", {}).get(pair, []))])
            chart = alt.Chart(line).mark_line(strokeWidth=2).encode(
                x=alt.X("day:Q", title="Days from today"), y=alt.Y("stock_t:Q", title="Stock (tonnes)"), color=SCENARIO,
                tooltip=["scenario", alt.Tooltip("day:Q", title="Day"), alt.Tooltip("stock_t:Q", title="Stock (t)")])
            best = next((x for x in alts if x["material"] == pair.split("/")[-1] and not x["upstream_risk"]), None)
            if best:
                chart += alt.Chart(pd.DataFrame([{"day": best["ready_in_days"]}])).mark_rule(
                    strokeDash=[4, 4], color=GREEN).encode(x="day:Q", tooltip=[alt.Tooltip("day:Q", title=f"{best['name']} ready")])
            st.altair_chart(styled(chart.properties(height=230)), width="stretch")
            if best:
                st.html(f'<p class="note">Dashed line: {esc(best["name"])} can deliver from day {best["ready_in_days"]}.</p>')
    with c2.container(border=True, key="panel_coverage"):
        title("Days of stock", "Days a plant could run on its stock alone if nothing arrived, and the first day "
                               "without stock.")
        day = lambda d: f"day {d}" if d is not None else "never"  # noqa: E731
        grid(["Plant · material", "Days of stock", "Runs out", "With action"],
             [[pair_label(k), f"{v:g} days", day(a["first_shortage_day"].get(k)), day(b["first_shortage_day"].get(k))]
              for k, v in a["inventory_coverage_days"].items()], num=1, wrap=0)
    if res.get("scenario_table"):
        with st.container(border=True, key="panel_outage"):
            title("If the outage lasts longer", "Lost profit for 2, 4 and 8 weeks, with no action and with action")
            df = table(res["scenario_table"])
            if df is not None and {"weeks", "mitigation", "total_lost_meters", "total_lost_margin_eur"} <= set(df.columns):
                df["outage"] = df["weeks"].map(lambda v: f"{v:g} weeks")
                df["scenario"] = df["mitigation"].map({False: NO_ACTION, True: WITH_ACTION})
                o1, o2 = st.columns([1, 1.2], gap="medium")
                o1.altair_chart(styled(alt.Chart(df).mark_bar().encode(
                    x=alt.X("outage:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)), xOffset="scenario:N",
                    y=alt.Y("total_lost_margin_eur:Q", title="Lost profit",
                            axis=alt.Axis(labelExpr="'€' + format(datum.value, '~s')")), color=SCENARIO,
                    tooltip=["outage", "scenario", alt.Tooltip("total_lost_meters:Q", title="Pipe we can't make (m)", format=","),
                             alt.Tooltip("total_lost_margin_eur:Q", title="Lost profit (€)", format=",")])
                    .properties(height=230)), width="stretch")
                money = lambda v: f"€{v:,}" if isinstance(v, (int, float)) else "—"  # noqa: E731
                with o2:
                    grid(["Outage", "Plan", "Pipe lost", "Lost profit", "Extra cost"],
                         [[f"{r['weeks']:g} weeks", WITH_ACTION if r["mitigation"] else NO_ACTION,
                           f"{r['total_lost_meters']:,} m", money(r["total_lost_margin_eur"]),
                           money(r.get("mitigation_extra_cost_eur"))] for r in res["scenario_table"]], num=2)
            else:
                show(res["scenario_table"])
    with st.container(border=True, key="panel_products"):
        title("Products we can't make", "Metres of pipe lost per product. Hover a bar for the plant and lost profit.")
        prows = [dict(p, scenario=s, name=NAMES.get(p["product"], p["product"]), plant_name=NAMES.get(p["plant"], p["plant"]))
                 for s, sim in ((NO_ACTION, a), (WITH_ACTION, b)) for p in sim["affected_products"]]
        if prows:
            st.altair_chart(styled(alt.Chart(pd.DataFrame(prows)).mark_bar().encode(
                y=alt.Y("name:N", title=None, sort=None, axis=alt.Axis(labelLimit=0)), yOffset="scenario:N",
                x=alt.X("lost_meters:Q", title="Pipe we can't make (m)", axis=alt.Axis(format="~s")), color=SCENARIO,
                tooltip=[alt.Tooltip("name:N", title="Product"), alt.Tooltip("plant_name:N", title="Plant"), "scenario",
                         alt.Tooltip("lost_meters:Q", title="Pipe we can't make (m)", format=","),
                         alt.Tooltip("lost_margin_eur:Q", title="Lost profit (€)", format=","),
                         alt.Tooltip("lost_revenue_eur:Q", title="Lost sales (€)", format=",")])
                .properties(height={"step": 36, "for": "position"})), width="stretch")
        else:
            st.html('<p class="note">No product loses output in this scenario.</p>')


def alternatives_tab() -> None:
    steps = [no_ids(x.rstrip(";")).replace("lost margin", "lost profit")
             for x in re.split(r"(?<=[.;])\s+", rec) if x.strip()]
    with st.container(border=True, key="panel_plan"):
        title("Recommended action")
        st.html('<ul class="rows rec">' + "".join(f"<li>{esc(x[:1].upper() + x[1:])}</li>" for x in steps) + "</ul>"
                if steps else '<p class="note">No recommendation for this scenario.</p>')
    with st.container(border=True, key="panel_alternatives"):
        title("Suppliers who can step in", "Soonest first, then cheapest. Can deliver from = delivery time plus any "
                                           "approval tests for a new supplier.")
        if alts:
            grid(["#", "Supplier", "Material", "Approval tests", "Hit by the outage too?", "Can deliver from",
                  "Spare capacity (t/month)", "Price (€/t)"],
                 [[x["rank"], x["name"], mname(x["material"]), "needed" if x["needs_qualification"] else "not needed",
                   "yes" if x["upstream_risk"] else "no", f"day {x['ready_in_days']}", f"{x['spare_t_per_month']:,.0f}",
                   f"€{x['price_eur_t']:,.0f}"] for x in alts], num=5)
            st.html('<p class="note">Hit by the outage too = this supplier itself buys from the supplier that is down, so it '
                    "may not be able to deliver.</p>")
        else:
            st.html('<p class="note">No alternative supplier in the data for these materials.</p>')
    if res["emails"]:
        with st.container(border=True, key="panel_rfq"):
            title("Quote request e-mails (drafts)", "One draft per supplier. Edit, copy and send it yourself: nothing is "
                                                    "sent from here.")
            emails_view("")


t_alt, t_tr, t_sig, t_ev, t_ask = st.tabs(["Alternatives & e-mails", "Trace a product", "Signals",
                                           "Assumptions & sources", "Ask a question"])
with t_alt:
    alternatives_tab()
with t_tr:
    trace_tab()
with t_sig:
    signals()
with t_ev:
    evidence()
with t_ask:
    ask()
