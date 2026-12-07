"""Load data/*.csv into Neo4j (Aura Free or local).  pip install neo4j
NEO4J_URI=neo4j+s://xxxx.databases.neo4j.io NEO4J_USER=neo4j NEO4J_PASSWORD=... python3 load_neo4j.py
Graph: (Supplier|Plant)-[:SUPPLIES {material,share,lead_days,verified,evidence}]->(Supplier|Plant)
       (Product)-[:USES {kg_per_m}]->(Material), (Product)-[:MADE_AT]->(Plant), (Plant)-[:HOLDS {stock_t,...}]->(Material)
       (Supplier)-[:CAN_SUPPLY {spare_t_per_month,price_eur_t,lead_days,qualification_days}]->(Material)  # alternatives
"""
import csv, os
from neo4j import GraphDatabase
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
rd = lambda n: list(csv.DictReader(open(os.path.join(D, n))))
drv = GraphDatabase.driver(os.environ["NEO4J_URI"], auth=(os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]))
with drv.session() as s:
    s.run("MATCH (n) DETACH DELETE n")
    for q in ["CREATE CONSTRAINT IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE"]: s.run(q)
    s.run("UNWIND $r AS r CREATE (:Entity:Plant {id:r.id,name:r.name,country:r.country,lat:toFloat(r.lat),lon:toFloat(r.lon)})", r=rd("plants.csv"))
    s.run("UNWIND $r AS r CREATE (:Entity:Supplier {id:r.id,name:r.name,country:r.country,city:r.city,lat:toFloat(r.lat),lon:toFloat(r.lon),tier:toInteger(r.tier),buffer_days:toInteger(r.buffer_days)})", r=rd("suppliers.csv"))
    s.run("UNWIND $r AS r CREATE (:Entity:Material {id:r.id,name:r.name,category:r.category,qualification_required:r.qualification_required='1'})", r=rd("materials.csv"))
    s.run("UNWIND $r AS r CREATE (:Entity:Product {id:r.id,name:r.name,meters_per_week:toInteger(r.meters_per_week),price_eur_m:toFloat(r.price_eur_m),margin_eur_m:toFloat(r.margin_eur_m)})", r=rd("products.csv"))
    s.run("UNWIND $r AS r MATCH (p:Product {id:r.id}),(pl:Plant {id:r.plant}) CREATE (p)-[:MADE_AT]->(pl)", r=rd("products.csv"))
    s.run("UNWIND $r AS r MATCH (a:Entity {id:r.src}),(b:Entity {id:r.dst}) CREATE (a)-[:SUPPLIES {material:r.material,share:toFloat(r.share),lead_days:toInteger(r.lead_days),verified:r.verified='1',evidence:r.evidence}]->(b)", r=rd("supply_edges.csv"))
    s.run("UNWIND $r AS r MATCH (p:Product {id:r.product}),(m:Material {id:r.material}) CREATE (p)-[:USES {kg_per_m:toFloat(r.kg_per_m)}]->(m)", r=rd("bom.csv"))
    s.run("UNWIND $r AS r MATCH (p:Plant {id:r.plant}),(m:Material {id:r.material}) CREATE (p)-[:HOLDS {stock_t:toFloat(r.stock_t),safety_stock_t:toFloat(r.safety_stock_t),consumption_t_per_day:toFloat(r.consumption_t_per_day)}]->(m)", r=rd("inventory.csv"))
    s.run("UNWIND $r AS r MATCH (s:Supplier {id:r.supplier}),(m:Material {id:r.material}) CREATE (s)-[:CAN_SUPPLY {spare_t_per_month:toFloat(r.spare_t_per_month),price_eur_t:toFloat(r.price_eur_t),lead_days:toInteger(r.lead_days),qualification_days:toInteger(r.qualification_days)}]->(m)", r=rd("alternatives.csv"))
    print(s.run("MATCH (n) RETURN count(n) AS nodes").single()["nodes"], "nodes loaded")
