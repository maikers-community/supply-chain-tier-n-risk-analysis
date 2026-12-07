"""Supply graph for the dependency view and map. Owner: B.
Downstream tracing runs as Cypher on Neo4j when NEO4J_URI is set and reachable (load it with load_neo4j.py);
otherwise the same rule runs in plain Python on data/*.csv. Node/edge attributes come from the CSVs either way.
"""
import csv
import os
import ssl
import time
from collections import defaultdict

import certifi
from neo4j import GraphDatabase, Query

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _rd(name):
    with open(os.path.join(D, name)) as f:
        return list(csv.DictReader(f))


SUPPLIERS = {r["id"]: r for r in _rd("suppliers.csv")}
PLANTS = {r["id"]: r for r in _rd("plants.csv")}
PRODUCTS = _rd("products.csv")
EDGES = _rd("supply_edges.csv")
BOM = defaultdict(list)
KG_PER_M = {}
for r in _rd("bom.csv"):
    BOM[r["product"]].append(r["material"])
    KG_PER_M[(r["product"], r["material"])] = float(r["kg_per_m"])
MATERIALS = {r["id"]: r for r in _rd("materials.csv")}
RAW = {m for m, r in MATERIALS.items() if r["category"] == "raw"}
IN_MATS = defaultdict(set)
for e in EDGES:
    IN_MATS[e["dst"]].add(e["material"])


def _hit(disrupted):
    """Edge indices downstream of the disrupted nodes, and node -> materials whose supply is hit.
    Same rule as sim.py: an edge carrying material m is hit if its source lost m (or, for a source
    with no inbound m, lost a raw-material input, e.g. a cracker losing ethylene)."""
    hit, edges, changed = defaultdict(set), set(), True
    while changed:
        changed = False
        for i, e in enumerate(EDGES):
            s, m = e["src"], e["material"]
            if i not in edges and (s in disrupted or m in hit[s] or (m not in IN_MATS[s] and hit[s] & RAW)):
                edges.add(i)
                hit[e["dst"]].add(m)
                changed = True
    return edges, hit


NEO4J_TIMEOUT = 5.0  # seconds per connection/query, then the CSV copy is used
NEO4J_RETRY_AFTER = 60.0  # after a failure, skip Neo4j this long so requests don't each stall 5 s
_neo = {"driver": None, "down_until": 0.0}

# Hit SUPPLIES edges downstream of $ids, same rule as _hit and sim.py: consecutive links carry the same material,
# or a raw material feeds a node with no inbound link for the next material (cracker <- ethylene). Also in queries.cypher.
Q_HIT = """
WITH [(a)-[x:SUPPLIES]->(n) | n.id + '|' + x.material] AS inbound,
     COLLECT { MATCH (m:Material {category: 'raw'}) RETURN m.id } AS raws
MATCH (d:Entity) WHERE d.id IN $ids
MATCH p = (d)-[:SUPPLIES*1..8]->()
WITH relationships(p) AS rs, nodes(p) AS ns, inbound, raws
WHERE all(i IN range(0, size(rs) - 2) WHERE rs[i].material = rs[i + 1].material
          OR (rs[i].material IN raws AND NOT (ns[i + 1].id + '|' + rs[i + 1].material) IN inbound))
UNWIND rs AS r
RETURN DISTINCT startNode(r).id AS src, endNode(r).id AS dst, r.material AS material
"""


def _neo4j_hit(disrupted):
    """{(src, dst, material)} of hit edges from Neo4j, or None when it is not configured or not reachable."""
    if not os.getenv("NEO4J_URI") or time.monotonic() < _neo["down_until"]:
        return None
    try:
        if _neo["driver"] is None:
            uri, cfg = os.environ["NEO4J_URI"], {}
            if "+s://" in uri:  # verify TLS with certifi's CAs: some Python builds (python.org macOS) have no CA store
                uri, cfg = uri.replace("+s://", "://", 1), {"ssl_context": ssl.create_default_context(cafile=certifi.where())}
            _neo["driver"] = GraphDatabase.driver(
                uri, auth=(os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]),
                connection_timeout=NEO4J_TIMEOUT, connection_acquisition_timeout=NEO4J_TIMEOUT, **cfg)
        with _neo["driver"].session() as s:
            rows = s.run(Query(Q_HIT, timeout=NEO4J_TIMEOUT), ids=sorted(disrupted))
            return {(r["src"], r["dst"], r["material"]) for r in rows}
    except Exception:
        _neo["down_until"] = time.monotonic() + NEO4J_RETRY_AFTER
        if _neo["driver"] is not None:
            _neo["driver"].close()
            _neo["driver"] = None
        return None


def get_graph(disrupted: list[str], materials: bool = False) -> dict:
    """materials=True also adds one node per BOM material and a material -> product edge for each BOM line,
    so a product can be traced back to its materials (affected = that material is short at the product's plant)."""
    disrupted = set(disrupted)
    keys = _neo4j_hit(disrupted) if disrupted else None
    if keys is None:
        hit_edges, hit = _hit(disrupted)
    else:
        hit_edges = {i for i, e in enumerate(EDGES) if (e["src"], e["dst"], e["material"]) in keys}
        hit = defaultdict(set)
        for i in hit_edges:
            hit[EDGES[i]["dst"]].add(EDGES[i]["material"])
    nodes = {}
    for e in EDGES:
        for n in (e["src"], e["dst"]):
            if n in SUPPLIERS:
                r = SUPPLIERS[n]
                nodes[n] = {"id": n, "name": r["name"], "type": "supplier", "tier": int(r["tier"]),
                            "lat": float(r["lat"]), "lon": float(r["lon"]), "affected": n in disrupted or bool(hit[n])}
            elif n in PLANTS:
                r = PLANTS[n]
                nodes[n] = {"id": n, "name": r["name"], "type": "plant", "tier": None,
                            "lat": float(r["lat"]), "lon": float(r["lon"]), "affected": bool(hit[n])}
    edges = [{"src": e["src"], "dst": e["dst"], "material": e["material"], "share": float(e["share"]),
              "verified": e["verified"] == "1", "affected": i in hit_edges, "evidence": e["evidence"]}
             for i, e in enumerate(EDGES)]
    for p in PRODUCTS:
        lost = [m for m in BOM[p["id"]] if m in hit[p["plant"]]]
        nodes[p["id"]] = {"id": p["id"], "name": p["name"], "type": "product", "tier": None,
                          "lat": None, "lon": None, "affected": bool(lost)}
        edges.append({"src": p["plant"], "dst": p["id"], "material": (lost or BOM[p["id"]])[0], "share": None,
                      "verified": True, "affected": bool(lost), "evidence": "bill of materials"})
        for m in BOM[p["id"]] if materials else []:
            short = m in hit[p["plant"]]
            n = nodes.setdefault(m, {"id": m, "name": MATERIALS[m]["name"], "type": "material", "tier": None,
                                     "lat": None, "lon": None, "affected": False,
                                     "category": MATERIALS[m]["category"]})
            n["affected"] |= short
            edges.append({"src": m, "dst": p["id"], "material": m, "share": None,
                          "verified": True, "affected": short, "evidence": "bill of materials"})
    return {"nodes": list(nodes.values()), "edges": edges, "source": "csv" if keys is None else "neo4j"}


def trace(product_id: str) -> dict:
    """Finished product -> its bill of materials -> the plant -> every supplier chain behind each material.
    Same input rule as sim.py: a node is fed by links of the same material, else by its raw-material inputs.
    -> {"product", "name", "plant", "plant_name", "materials": [{"material", "name", "category", "kg_per_m",
        "links": [{"src", "src_name", "tier", "dst", "dst_name", "material", "material_name", "share", "verified",
                   "evidence", "depth"}]}]}; links in depth-first order, depth 1 = delivers to the plant."""
    p = next((x for x in PRODUCTS if x["id"] == product_id), None)
    if p is None:
        raise KeyError(product_id)
    incoming = defaultdict(list)
    for e in EDGES:
        incoming[e["dst"]].append(e)
    name = lambda n: (SUPPLIERS.get(n) or PLANTS.get(n) or {}).get("name", n)  # noqa: E731

    def links(node, mat, depth, seen):
        feed = [e for e in incoming[node] if e["material"] == mat] or [e for e in incoming[node] if e["material"] in RAW]
        out = []
        for e in feed:
            if e["src"] in seen:
                continue
            out.append({"src": e["src"], "src_name": name(e["src"]), "tier": int(SUPPLIERS[e["src"]]["tier"]),
                        "dst": e["dst"], "dst_name": name(e["dst"]), "material": e["material"],
                        "material_name": MATERIALS[e["material"]]["name"], "share": float(e["share"]),
                        "verified": e["verified"] == "1", "evidence": e["evidence"], "depth": depth})
            out += links(e["src"], e["material"], depth + 1, seen | {e["src"]})
        return out
    return {"product": p["id"], "name": p["name"], "plant": p["plant"], "plant_name": name(p["plant"]),
            "materials": [{"material": m, "name": MATERIALS[m]["name"], "category": MATERIALS[m]["category"],
                           "kg_per_m": KG_PER_M[(p["id"], m)], "links": links(p["plant"], m, 1, {p["plant"]})}
                          for m in BOM[p["id"]]]}
