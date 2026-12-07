"""Disruption impact simulation core (pure Python, no deps).
Usage: python3 sim.py S11 4          # supplier id, outage weeks
       python3 sim.py S11 4 --no-mitigation
Import: from sim import simulate, scenario_table, sensitivity
"""
import csv, os, sys, json
from collections import defaultdict
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
def rd(n):
    with open(os.path.join(D, n)) as f: return list(csv.DictReader(f))
BASE_PRICE = {"M_PE100":1200,"M_PP":1100,"M_PVC":850,"M_MB":2000}  # EUR/t reference (synthetic)

def load():
    S = {r["id"]: r for r in rd("suppliers.csv")}
    E = [dict(r, share=float(r["share"]), lead_days=int(r["lead_days"]), verified=int(r["verified"])) for r in rd("supply_edges.csv")]
    inv = {(r["plant"], r["material"]): r for r in rd("inventory.csv")}
    prods = rd("products.csv"); bom = rd("bom.csv"); alts = rd("alternatives.csv")
    mats = {r["id"]: r for r in rd("materials.csv")}
    return S, E, inv, prods, bom, alts, mats

def simulate(disrupted, weeks, mitigate=True, data=None, extra_days=60):
    S, E, inv, prods, bom, alts, mats = data or load()
    disrupted = set(disrupted if not isinstance(disrupted, str) else [disrupted])
    if disrupted - set(S): raise ValueError(f"unknown supplier id: {sorted(disrupted - set(S))}")
    incoming = defaultdict(list)
    for e in E: incoming[e["dst"]].append(e)
    def inputs(node, mat):
        """edges feeding mat into node; a producer with no inbound mat is fed by its raw-material inputs (cracker <- ethylene)"""
        return [e for e in incoming[node] if e["material"] == mat] or [e for e in incoming[node] if mats[e["material"]]["category"] == "raw"]

    memo = {}
    def avail(node, mat):
        """returns (availability 0..1, onset_days_until_effect_reaches_node_output)"""
        k = (node, mat)
        if k in memo: return memo[k]
        if node in disrupted: memo[k] = (0.0, 0); return memo[k]
        ins = inputs(node, mat)
        a, on = 1.0, 10**9
        for e in ins:
            ua, uon = avail(e["src"], e["material"])
            loss = e["share"] * (1 - ua)
            if loss > 1e-9:
                a -= loss
                on = min(on, uon + e["lead_days"] + int(S[e["src"]]["buffer_days"]) if e["src"] not in disrupted else e["lead_days"] + int(S[e["src"]]["buffer_days"]))
        memo[k] = (max(a, 0.0), on if on < 10**9 else 0)
        return memo[k]

    def chains(node, mat):
        """every route from a disrupted node to node: [(share of node's output, [disrupted..node], all links verified)]"""
        if node in disrupted: return [(1.0, [node], True)]
        ins = inputs(node, mat)
        return [(c * e["share"], ns + [node], v and e["verified"] == 1) for e in ins for c, ns, v in chains(e["src"], e["material"])]

    # loss pieces per (plant, material): (share_lost, onset_day, edge description)
    pieces = defaultdict(list); paths = []
    for e in E:
        if not e["dst"].startswith("P_"): continue
        ua, uon = avail(e["src"], e["material"])
        loss = e["share"] * (1 - ua)
        if loss > 1e-9:
            onset = e["lead_days"] + int(S[e["src"]]["buffer_days"]) + (0 if e["src"] in disrupted else uon)
            pieces[(e["dst"], e["material"])].append((loss, onset))
            ch = chains(e["src"], e["material"])
            paths.append({"plant": e["dst"], "material": e["material"], "via": e["src"], "share_lost": round(loss, 3), "onset_day": onset,
                          "chain": max(ch, key=lambda x: x[0])[1] + [e["dst"]], "verified": e["verified"] == 1 and all(v for _, _, v in ch)})
    inferred_used = sorted(f"{e['src']}->{e['dst']} {e['material']}" for e in E
                           if not e["verified"] and e["share"] * (1 - avail(e["src"], e["material"])[0]) > 1e-9)

    # alternatives capacity pool per material
    cand = defaultdict(list)
    for a in alts:
        if a["supplier"] in disrupted: continue
        start = int(a["lead_days"]) + (int(a["qualification_days"]) if mats[a["material"]]["qualification_required"] == "1" else 0)
        cand[a["material"]].append((start, float(a["spare_t_per_month"]) / 30, float(a["price_eur_t"]), a["supplier"]))

    horizon = int(weeks * 7) + extra_days
    stock = {k: float(v["stock_t"]) for k, v in inv.items()}
    cons = {k: float(v["consumption_t_per_day"]) for k, v in inv.items()}
    safety = {k: float(v["safety_stock_t"]) for k, v in inv.items()}
    unmet_frac = defaultdict(lambda: [0.0] * (horizon + 1))
    first_short = {}; first_breach = {}; extra_cost = 0.0; mit_t = defaultdict(float)
    track = [k for k in inv if k[1] in {m for _, m in pieces}]  # plant/material pairs of affected materials
    series = {k: [] for k in track}
    for day in range(horizon + 1):
        # lost inflow & mitigation pool for each material
        lost = {}
        for (pt, m), ps in pieces.items():
            s = sum(l for l, on in ps if on <= day < on + weeks * 7)  # weeks*7 days of lost supply from onset
            lost[(pt, m)] = s * cons[(pt, m)]
        for m in set(m for _, m in lost):
            tot = sum(v for (pt, mm), v in lost.items() if mm == m)
            cap = 0.0; cost = 0.0
            if mitigate:
                for start, perday, price, sid in sorted(cand[m], key=lambda x: x[2]):
                    if day >= start and cap < tot:
                        use = min(perday, tot - cap); cap += use; cost += use * (price - BASE_PRICE.get(m, price)); mit_t[(m, sid)] += use
            ratio = min(1.0, cap / tot) if tot > 0 else 0
            extra_cost += cost
            for (pt, mm) in list(lost):
                if mm == m: lost[(pt, mm)] *= (1 - ratio)
        for k in stock:
            need = cons[k]; stock[k] += -lost.get(k, 0.0)  # inflow shortfall vs. consumption
            if stock[k] < safety[k] and k not in first_breach and lost.get(k, 0) > 0: first_breach[k] = day
            if stock[k] < 0:
                unmet_frac[k][day] = min(1.0, -stock[k] / need) if need else 0; stock[k] = 0
                first_short.setdefault(k, day)
        for k in track: series[k].append(round(stock[k], 1))
    # production impact
    # a product is only limited by materials it uses
    bomp = defaultdict(list)
    for b in bom: bomp[b["product"]].append(b["material"])
    prod_out = []; tot_m = tot_margin = tot_rev = 0
    for p in prods:
        lost_m = 0.0
        for d in range(horizon + 1):
            frac = min([1 - unmet_frac[(p["plant"], m)][d] for m in bomp[p["id"]] if (p["plant"], m) in unmet_frac] or [1.0])
            lost_m += float(p["meters_per_week"]) / 7 * (1 - frac)
        if lost_m > 0.5:
            prod_out.append({"product": p["id"], "plant": p["plant"], "lost_meters": round(lost_m), "lost_margin_eur": round(lost_m * float(p["margin_eur_m"])), "lost_revenue_eur": round(lost_m * float(p["price_eur_m"]))})
            tot_m += lost_m; tot_margin += lost_m * float(p["margin_eur_m"]); tot_rev += lost_m * float(p["price_eur_m"])
    coverage = {f"{k[0]}/{k[1]}": round(float(inv[k]["stock_t"]) / cons[k], 1) for k in track}
    return {
        "disrupted": sorted(disrupted), "weeks": weeks, "mitigation": mitigate,
        "affected_paths": sorted(paths, key=lambda x: -x["share_lost"]),
        "inventory_coverage_days": coverage,
        "first_shortage_day": {f"{k[0]}/{k[1]}": v for k, v in first_short.items()},
        "first_safety_stock_breach_day": {f"{k[0]}/{k[1]}": v for k, v in first_breach.items()},
        "stock_t_by_day": {f"{k[0]}/{k[1]}": v for k, v in series.items()},
        "inferred_links_used": inferred_used,
        "affected_products": sorted(prod_out, key=lambda x: -x["lost_margin_eur"]),
        "total_lost_meters": round(tot_m), "total_lost_margin_eur": round(tot_margin), "total_lost_revenue_eur": round(tot_rev),
        "mitigation_extra_cost_eur": round(extra_cost) if mitigate else 0,
        "mitigation_volumes_t": {f"{m}<-{s}": round(v) for (m, s), v in mit_t.items()},
    }

SCENARIO_WEEKS = (2, 4, 8)
SUMMARY = ("total_lost_meters", "total_lost_margin_eur", "total_lost_revenue_eur", "mitigation_extra_cost_eur", "first_shortage_day")

def scenario_table(supplier_id, data=None):
    """6 rows: weeks 2/4/8 x mitigation off/on, summary figures only (dashboard table)."""
    data = data or load()
    return [{"weeks": float(w), "mitigation": m, **{k: r[k] for k in SUMMARY}}
            for w in SCENARIO_WEEKS for m in (False, True) for r in [simulate(supplier_id, w, m, data)]]

def sensitivity(supplier_id, weeks, data=None):
    """Loss (no mitigation) if the inferred links are real vs. if only verified links exist."""
    S, E, *rest = data or load()
    full = simulate(supplier_id, weeks, False, (S, E, *rest))
    ver = simulate(supplier_id, weeks, False, (S, [e for e in E if e["verified"]], *rest))
    out = {"weeks": weeks, "mitigation": False}
    for name, key in (("meters", "total_lost_meters"), ("margin_eur", "total_lost_margin_eur")):
        out |= {f"with_inferred_{name}": full[key], f"verified_only_{name}": ver[key], f"delta_{name}": full[key] - ver[key]}
    return out | {"inferred_edges": full["inferred_links_used"]}

if __name__ == "__main__":
    sid = sys.argv[1]; wk = float(sys.argv[2]); mit = "--no-mitigation" not in sys.argv
    print(json.dumps(simulate(sid, wk, mit), indent=1))
