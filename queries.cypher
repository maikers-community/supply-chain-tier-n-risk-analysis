// Cypher for the supply graph loaded by load_neo4j.py. Owner: B. Parameters: :param ids => ['S11'] etc.
// Graph: (Supplier|Plant)-[:SUPPLIES {material,share,lead_days,verified,evidence}]->(Supplier|Plant),
//        (Product)-[:MADE_AT]->(Plant), (Product)-[:USES]->(Material), (Plant)-[:HOLDS]->(Material),
//        (Supplier)-[:CAN_SUPPLY]->(Material). Every node also has the label :Entity and an id.

// 1. Load check. Expected: Material 11, Plant 2, Product 7, Supplier 21;
//    CAN_SUPPLY 10, HOLDS 14, MADE_AT 7, SUPPLIES 34, USES 23.
MATCH (n:Entity) UNWIND [l IN labels(n) WHERE l <> 'Entity'] AS label
RETURN label, count(*) AS n ORDER BY label;
MATCH ()-[r]->() RETURN type(r) AS rel, count(*) AS n ORDER BY rel;

// 2. Impact tracing (used by backend/graph.py): SUPPLIES edges hit downstream of $ids.
//    Consecutive links carry the same material, or a raw material feeds a node that has no inbound link
//    for the next material (cracker <- ethylene). Same rule as sim.py.
WITH [(a)-[x:SUPPLIES]->(n) | n.id + '|' + x.material] AS inbound,
     COLLECT { MATCH (m:Material {category: 'raw'}) RETURN m.id } AS raws
MATCH (d:Entity) WHERE d.id IN $ids
MATCH p = (d)-[:SUPPLIES*1..8]->()
WITH relationships(p) AS rs, nodes(p) AS ns, inbound, raws
WHERE all(i IN range(0, size(rs) - 2) WHERE rs[i].material = rs[i + 1].material
          OR (rs[i].material IN raws AND NOT (ns[i + 1].id + '|' + rs[i + 1].material) IN inbound))
UNWIND rs AS r
RETURN DISTINCT startNode(r).id AS src, endNode(r).id AS dst, r.material AS material;

// 3. All Tier-1/2/3 suppliers behind a product ($product = 'PE100-110'), per material it uses,
//    and whether the route is fully verified.
MATCH (p:Product {id: $product})-[:MADE_AT]->(pl:Plant), (p)-[:USES]->(m:Material)
MATCH path = (s:Supplier)-[:SUPPLIES*1..4]->(pl)
WHERE last(relationships(path)).material = m.id
RETURN s.tier AS tier, s.id AS id, s.name AS name, m.id AS material,
       [x IN nodes(path) | x.id] AS route, all(r IN relationships(path) WHERE r.verified) AS verified
ORDER BY tier, id, material;

// 4. Single-source risk: a plant or supplier that gets a material from exactly one supplier.
MATCH (s)-[r:SUPPLIES]->(buyer)
WITH buyer, r.material AS material, collect(s.id) AS sources, sum(r.share) AS share
WHERE size(sources) = 1
RETURN buyer.id AS buyer, material, sources[0] AS only_source, share
ORDER BY buyer, material;

// 5. Unverified (inferred) links and their evidence.
MATCH (a)-[r:SUPPLIES {verified: false}]->(b)
RETURN a.id AS src, a.name AS src_name, b.id AS dst, r.material AS material, r.share AS share, r.evidence AS evidence
ORDER BY src, dst, material;
