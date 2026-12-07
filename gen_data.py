"""Synthetic supply-chain dataset for 'PolyPipe GmbH' (fictional plastic pipe maker).
All companies/numbers are invented. Run: python3 gen_data.py  -> writes data/*.csv + data/news_events.json
"""
import csv, json, os
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"); os.makedirs(D, exist_ok=True)
def w(name, header, rows):
    with open(os.path.join(D, name), "w", newline="") as f:
        c = csv.writer(f); c.writerow(header); c.writerows(rows)

plants = [("P_HAM","Werk Hamm","DE",51.68,7.82), ("P_POZ","Werk Poznan","PL",52.41,16.93)]
w("plants.csv", ["id","name","country","lat","lon"], plants)

# id, name, unit, category, qualification_required (pressure-pipe grade needs re-qualification when supplier changes)
materials = [
 ("M_PE100","PE100 granulate","t","polymer",1), ("M_PP","PP copolymer granulate","t","polymer",1),
 ("M_PVC","PVC-U resin compound","t","polymer",0), ("M_MB","Carbon black masterbatch","t","additive",0),
 ("M_STAB","Heat stabiliser","t","additive",0), ("M_CACO3","Calcium carbonate filler","t","filler",0),
 ("M_PACK","Packaging film & caps","t","component",0),
 ("M_ETH","Ethylene","t","raw",0), ("M_NAPH","Naphtha","t","raw",0), ("M_CL2","Chlorine","t","raw",0), ("M_CB","Carbon black","t","raw",0)]
w("materials.csv", ["id","name","unit","category","qualification_required"], materials)

# id, name, country, city, lat, lon, tier, buffer_days (own stock that cushions upstream outages)
suppliers = [
 ("S01","Rhein Polymer Handel","DE","Cologne",50.94,6.96,1,4), ("S02","Baltic Compounds","PL","Gdansk",54.35,18.65,1,3),
 ("S03","Nordic PVC Distribution","DE","Hamburg",53.55,9.99,1,10), ("S04","ColorTec Masterbatch","FR","Lyon",45.76,4.84,1,15),
 ("S05","StabChem","BE","Ghent",51.05,3.72,1,20), ("S06","PackRight","PL","Lodz",51.76,19.46,1,10),
 ("S07","Alpen Filler","AT","Salzburg",47.80,13.04,1,20),
 ("S08","Gulf Polymers Trading","NL","Rotterdam",51.92,4.48,1,10), ("S09","Iberia Resins","ES","Tarragona",41.12,1.25,1,7),
 ("S10","AsiaPoly Export","KR","Ulsan",35.54,129.31,1,20),
 ("S11","Polyvest Petrochemicals","BE","Antwerp",51.22,4.40,2,3), ("S12","Nordlyst Polyolefins","SE","Stenungsund",58.07,11.82,2,8),
 ("S13","Vinylis Chemicals","DE","Schkopau",51.39,11.96,2,10), ("S14","Carbonex","DE","Hanau",50.13,8.92,2,12),
 ("S16","Rhine Crackers","NL","Rotterdam",51.89,4.30,3,5), ("S17","Baltic Refinery","PL","Gdansk",54.40,18.70,3,10),
 ("S18","Salt & Chlor Works","DE","Bitterfeld",51.62,12.32,3,8),
 # not yet suppliers: alternative candidates
 ("S19","Silesia Resins","PL","Katowice",50.26,19.02,1,10), ("S20","ColorLine Masterbatch","IT","Milan",45.46,9.19,1,10),
 ("S22","Adria Polyolefins","IT","Trieste",45.65,13.78,1,8), ("S23","Egeus Polymers","TR","Aliaga",38.80,26.97,1,12)]
w("suppliers.csv", ["id","name","country","city","lat","lon","tier","buffer_days"], suppliers)

# src, dst, material(=output material of dst that this edge feeds), share, lead_days, verified, evidence
E = [
 # tier1 -> plants
 ("S01","P_HAM","M_PE100",.70,4,1,"contract"),("S08","P_HAM","M_PE100",.15,9,1,"contract"),("S02","P_HAM","M_PE100",.15,6,1,"contract"),
 ("S02","P_POZ","M_PE100",.60,2,1,"contract"),("S01","P_POZ","M_PE100",.20,5,1,"contract"),("S09","P_POZ","M_PE100",.20,10,1,"contract"),
 ("S01","P_HAM","M_PP",.60,4,1,"contract"),("S09","P_HAM","M_PP",.40,10,1,"contract"),
 ("S02","P_POZ","M_PP",.70,2,1,"contract"),("S01","P_POZ","M_PP",.30,5,1,"contract"),
 ("S03","P_HAM","M_PVC",1.0,3,1,"contract"),("S03","P_POZ","M_PVC",1.0,4,1,"contract"),
 ("S04","P_HAM","M_MB",1.0,5,1,"contract"),("S04","P_POZ","M_MB",1.0,5,1,"contract"),
 ("S05","P_HAM","M_STAB",1.0,4,1,"contract"),("S05","P_POZ","M_STAB",1.0,5,1,"contract"),
 ("S07","P_HAM","M_CACO3",1.0,3,1,"contract"),("S07","P_POZ","M_CACO3",1.0,4,1,"contract"),
 ("S06","P_HAM","M_PACK",1.0,3,1,"contract"),("S06","P_POZ","M_PACK",1.0,1,1,"contract"),
 # tier2 -> tier1
 ("S11","S01","M_PE100",.85,3,1,"supplier declaration"),("S12","S01","M_PE100",.15,6,1,"supplier declaration"),
 ("S11","S01","M_PP",.50,3,1,"supplier declaration"),
 ("S11","S02","M_PE100",.40,3,0,"inferred: customs/shipping data"),("S12","S02","M_PE100",.50,6,1,"supplier declaration"),
 ("S11","S02","M_PP",.35,3,0,"inferred: customs/shipping data"),
 ("S12","S08","M_PE100",.60,4,1,"supplier declaration"),
 ("S13","S03","M_PVC",.80,2,1,"supplier declaration"),("S14","S04","M_MB",.90,3,1,"supplier declaration"),
 # tier3 -> tier2
 ("S16","S11","M_PE100",.60,2,1,"public report"),("S16","S11","M_PP",.60,2,1,"public report"),
 ("S16","S12","M_PE100",.20,3,0,"inferred: trade press"),
 ("S18","S13","M_PVC",.70,2,1,"public report"),("S17","S16","M_ETH",1.0,4,1,"public report")]
w("supply_edges.csv", ["src","dst","material","share","lead_days","verified","evidence"], E)

# id, name, plant, meters_per_week, price_eur_m, margin_eur_m
products = [("PE100-110","PE100 pressure pipe 110mm SDR11","P_HAM",60000,9.2,2.1),("PE100-160","PE100 pressure pipe 160mm SDR11","P_HAM",25000,19.0,4.0),
 ("PE100-63","PE100 pressure pipe 63mm SDR11","P_POZ",90000,3.9,0.9),("PP-DR-200","PP drain pipe 200mm","P_HAM",40000,7.8,1.6),
 ("PP-DR-110","PP drain pipe 110mm","P_POZ",70000,3.1,0.7),("PVC-SW-160","PVC sewer pipe 160mm","P_HAM",45000,8.5,1.9),
 ("PVC-SW-250","PVC sewer pipe 250mm","P_POZ",20000,17.0,3.4)]
w("products.csv", ["id","name","plant","meters_per_week","price_eur_m","margin_eur_m"], products)

# product, material, kg per meter
B = {"PE100-110":{"M_PE100":3.0,"M_MB":.06},"PE100-160":{"M_PE100":6.2,"M_MB":.12},"PE100-63":{"M_PE100":1.2,"M_MB":.024},
     "PP-DR-200":{"M_PP":2.6,"M_MB":.03},"PP-DR-110":{"M_PP":1.1,"M_MB":.015},
     "PVC-SW-160":{"M_PVC":3.4,"M_STAB":.1,"M_CACO3":.3},"PVC-SW-250":{"M_PVC":6.9,"M_STAB":.2,"M_CACO3":.6}}
bom=[]
for p,m in B.items():
    m=dict(m); m["M_PACK"]=.02
    for mat,kg in m.items(): bom.append((p,mat,kg))
w("bom.csv", ["product","material","kg_per_m"], bom)

# inventory = coverage days x daily consumption (computed so numbers are consistent)
cons={}
pl={p[0]:p[2] for p in products}; mw={p[0]:p[3] for p in products}
for p,mat,kg in bom: cons[(pl[p],mat)]=cons.get((pl[p],mat),0)+mw[p]*kg/7/1000  # t/day
cover={("P_HAM","M_PE100"):8,("P_POZ","M_PE100"):10,("P_HAM","M_PP"):30,("P_POZ","M_PP"):9,("P_HAM","M_PVC"):18,("P_POZ","M_PVC"):15}
inv=[]
for (pt,mat),c in sorted(cons.items()):
    d=cover.get((pt,mat),30)
    inv.append((pt,mat,round(c*d,1),round(c*5,1),round(c,2)))
w("inventory.csv", ["plant","material","stock_t","safety_stock_t","consumption_t_per_day"], inv)

# alternatives: supplier, material, spare capacity t/month, price EUR/t, lead_days, qualification_days (0 if not needed)
alts=[("S08","M_PE100",300,1280,9,0),("S09","M_PE100",250,1310,10,0),("S10","M_PE100",1500,1190,35,40),
      ("S22","M_PE100",600,1340,6,45),("S23","M_PE100",1200,1230,12,45),
      ("S08","M_PP",200,1150,9,0),("S09","M_PP",200,1170,10,0),("S22","M_PP",500,1180,6,30),
      ("S19","M_PVC",800,880,3,0),("S20","M_MB",50,2100,6,0)]
w("alternatives.csv", ["supplier","material","spare_t_per_month","price_eur_t","lead_days","qualification_days"], alts)

news=[
 {"id":"N1","date":"2026-12-07","source":"Chemical Trade Wire (simulated)","headline":"Polyvest Petrochemicals halts Antwerp polyolefin site after cracker fault; restart expected in about four weeks","body":"Polyvest Petrochemicals said it has temporarily shut its Antwerp polyethylene and polypropylene production after a technical fault at its feed cracker. The company expects a restart in roughly four weeks. Customers across Europe have been told to expect allocation of PE100 and PP grades.","expected":{"company":"S11","weeks":4}},
 {"id":"N2","date":"2026-12-07","source":"Port Daily (simulated)","headline":"Short strike at Rotterdam container terminal ends after one day","body":"A one-day strike at a Rotterdam terminal ended overnight. Operations are back to normal.","expected":{"company":None,"weeks":0}},
 {"id":"N3","date":"2026-12-07","source":"Regional Weather (simulated)","headline":"Heavy snow warning for Salzburg region","body":"Heavy snow is forecast in the Salzburg area for the next two days, road transport may be delayed.","expected":{"company":"S07","weeks":0.3}},
 {"id":"N4","date":"2026-12-07","source":"Market Brief (simulated)","headline":"Unrelated chemicals maker reports quarterly profit","body":"A chemicals company with no link to PolyPipe's network reports Q3 earnings above forecasts.","expected":{"company":None,"weeks":0}}]
json.dump(news, open(os.path.join(D,"news_events.json"),"w"), indent=1)
print("ok:", os.listdir(D))
