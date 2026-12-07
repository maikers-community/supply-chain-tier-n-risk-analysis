"""RFQ e-mail drafts to alternative suppliers. Owner: A. Drafts only: never sent.
The template is the source of truth: every number in it comes from sim.simulate or the CSVs.
With OPENAI_API_KEY the LLM only polishes the wording; if it adds, drops or changes any number, the template is kept.
"""
import csv
import os
import re
from datetime import date, timedelta
from functools import lru_cache

import sim
from backend import events

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
with open(os.path.join(D, "suppliers.csv")) as f:
    SUPPLIERS = {r["id"]: r for r in csv.DictReader(f)}
with open(os.path.join(D, "materials.csv")) as f:
    MATERIALS = {r["id"]: r for r in csv.DictReader(f)}
with open(os.path.join(D, "plants.csv")) as f:
    PLANTS = {r["id"]: r for r in csv.DictReader(f)}
with open(os.path.join(D, "alternatives.csv")) as f:
    ALTS = {(r["supplier"], r["material"]): r for r in csv.DictReader(f)}
DATA = sim.load()
COMPANY = "PolyPipe GmbH"
POLISH_PROMPT = """You polish a procurement request-for-quotation e-mail. Make it concise, courteous and professional.
Keep every number, date, unit, material name and company name exactly as given. Do not add any new number or fact.
Keep the statement that this is a request for quotation only, not an order.
Return ONLY JSON: {"subject": str, "body": str}"""
NUM = re.compile(r"\d+(?:[.,:/-]\d+)*")


@lru_cache(maxsize=32)
def _sim(supplier_id: str, weeks: float, mitigate: bool) -> dict:
    return sim.simulate(supplier_id, weeks, mitigate=mitigate, data=DATA)


def ready_in_days(supplier_id: str, material_id: str) -> int | None:
    """Same rule as api.alternatives() ranking: lead_days + qualification_days if the material needs qualification."""
    alt = ALTS.get((supplier_id, material_id))
    if not alt:
        return None
    qual = int(alt["qualification_days"]) if MATERIALS.get(material_id, {}).get("qualification_required") == "1" else 0
    return int(alt["lead_days"]) + qual


def _facts(supplier_id, material_id, weeks, context):
    """Needed tons and requested delivery date for one material, from the sim (or explicit context).
    Requested date = max(first safety-stock breach, this supplier's ready_in_days): never earlier than feasible."""
    ev = context.get("event") or {}
    disrupted = context.get("disrupted") or ev.get("company_id")
    today = context.get("today") or date.today()
    alt = ALTS.get((supplier_id, material_id), {})
    tons = context.get("needed_t", {}).get(material_id) if isinstance(context.get("needed_t"), dict) else None
    due_days, plants = None, set()
    if disrupted in SUPPLIERS:
        mit, nomit = _sim(disrupted, float(weeks), True), _sim(disrupted, float(weeks), False)
        if tons is None:
            tons = mit["mitigation_volumes_t"].get(f"{material_id}<-{supplier_id}")
        days = [d for k, d in nomit["first_safety_stock_breach_day"].items() if k.endswith("/" + material_id)]
        due_days = min(days) if days else None
        plants = {p["plant"] for p in nomit["affected_paths"] if p["material"] == material_id}
    need_days = due_days
    ready = ready_in_days(supplier_id, material_id)
    if ready is not None:
        due_days = ready if due_days is None else max(due_days, ready)
    late = need_days is not None and due_days is not None and due_days > need_days
    return {
        "name": MATERIALS.get(material_id, {}).get("name", material_id),
        "tons": tons or None,
        "spare": alt.get("spare_t_per_month"),
        "due": today + timedelta(days=due_days) if due_days is not None else None,
        "need": today + timedelta(days=need_days) if late else None,  # set only when the supplier cannot make it
        "plants": sorted(plants),
        "qualification": MATERIALS.get(material_id, {}).get("qualification_required") == "1"
        and int(alt.get("qualification_days") or 0) > 0,  # not yet qualified at this supplier
    }


def template_email(supplier_id: str, material_id: str, weeks: float, context: dict) -> dict:
    sup = SUPPLIERS.get(supplier_id, {}).get("name", supplier_id)
    mats = list(dict.fromkeys(m.strip() for m in str(material_id or "").split(",") if m.strip()))  # "M_PP, M_PE100"
    facts = [_facts(supplier_id, m, weeks, context) for m in mats]
    plants = sorted({p for f in facts for p in f["plants"]}) or ["P_HAM", "P_POZ"]
    sites = " and ".join(f"{PLANTS[p]['name']} ({PLANTS[p]['country']})" for p in plants if p in PLANTS)
    lines, notes = [], []
    for f in facts:
        qty = f"{f['tons']:,} t" if f["tons"] else (f"up to your spare capacity of {f['spare']} t/month" if f["spare"] else "volume to be agreed")
        if f["need"]:
            due = (f", earliest feasible delivery after lead time and qualification: {f['due']:%Y-%m-%d} "
                   f"(our need starts {f['need']:%Y-%m-%d}; this does not cover the gap before that date)")
            notes.append(f"{f['name']}: {sup} can deliver {f['due']:%Y-%m-%d} at the earliest (lead time + qualification), "
                         f"after the need date {f['need']:%Y-%m-%d}; this RFQ does not cover that gap.")
        else:
            due = f", delivered by {f['due']:%Y-%m-%d}" if f["due"] else ""
        lines.append(f"- {f['name']}: {qty}{due}")
    docs = any(f["qualification"] for f in facts)
    names = ", ".join(f["name"] for f in facts) or "additional material"
    body = (
        f"Dear {sup} team,\n\n"
        f"Due to a supply disruption at one of our upstream suppliers, {COMPANY} is sourcing additional volumes "
        f"for the next {weeks:g} weeks for our plant(s) {sites}.\n\n"
        "Requested quantities and delivery dates:\n" + "\n".join(lines) + "\n\n"
        "Could you please confirm by return:\n"
        "1. The volume you can commit and your earliest possible delivery date\n"
        "2. Your spot price (EUR/t) and Incoterms\n"
        "3. Your fastest achievable lead time from order to delivery\n"
        + ("4. Technical datasheets and certificates, as these grades require qualification at our plants\n" if docs else "")
        + "\nThis is a request for quotation only, not an order.\n\n"
        f"Kind regards,\nProcurement, {COMPANY}"
    )
    return {"subject": f"RFQ: {names}, spot supply for the next {weeks:g} weeks", "body": body, "notes": notes}


def _numbers(s: str) -> set:
    return set(NUM.findall(re.sub(r"(?m)^\s*\d+\.\s", "", s)))  # ignore list markers "1. "


def _same_numbers(a: str, b: str) -> bool:
    return _numbers(a) == _numbers(b)


def draft_email(supplier_id: str, material_id: str, weeks: float, context: dict) -> dict:
    """material_id may list several materials, comma separated (one e-mail per supplier).
    -> {"subject", "body", "notes": [str]}; notes explain any line whose earliest feasible date is after the need date."""
    t = template_email(supplier_id, material_id, weeks, context or {})
    try:
        p = events.llm_json(POLISH_PROMPT, f"Subject: {t['subject']}\n\n{t['body']}")
    except Exception:
        return t
    if not p or not isinstance(p.get("subject"), str) or not isinstance(p.get("body"), str):
        return t
    full_t, full_p = t["subject"] + "\n" + t["body"], p["subject"] + "\n" + p["body"]
    if not _same_numbers(full_t, full_p) or "not an order" not in p["body"]             or ("does not cover" in t["body"]) != ("does not cover" in p["body"]):
        return t  # LLM changed a figure or date, or dropped the gap warning: keep the verified template
    return {"subject": p["subject"], "body": p["body"], "notes": t["notes"]}
