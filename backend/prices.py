"""Price signals. Owner: A.
price_alerts(): data/prices.csv, ILLUSTRATIVE (synthetic, not market data): 12 weekly prices for ethylene, PE100 granulate
and PP copolymer granulate -> [{"material", "price_eur_t", "change_pct", "alert"}]; change from the first to the last week;
"alert" is a message if |change| > 15%, else "" (falsy).
market_indicators(): data/worldbank_prices.csv, REAL monthly prices from the World Bank Pink Sheet (Brent crude oil,
European natural gas: the World Bank publishes no polymer prices, so these are the cost drivers of our materials).
Refresh the snapshot with: python3 -m backend.prices  (downloads the Pink Sheet; the app itself never goes online for it)
"""
import csv
import io
import os
import re
import sys
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date
from xml.etree import ElementTree as ET

D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
ALERT_PCT = 15.0  # flag moves above this over the series window
SOURCE = "illustrative synthetic series (not market data)"
with open(os.path.join(D, "materials.csv")) as f:
    NAMES = {r["id"]: r["name"] for r in csv.DictReader(f)}


def load() -> dict:
    """material id -> [(week_start, price_eur_t)] in date order."""
    series = defaultdict(list)
    with open(os.path.join(D, "prices.csv")) as f:
        for r in csv.DictReader(f):
            series[r["material"]].append((r["week_start"], float(r["price_eur_t"])))
    return {m: sorted(v) for m, v in series.items()}


def price_alerts() -> list[dict]:
    out = []
    for m, s in load().items():
        first, last = s[0][1], s[-1][1]
        pct = round((last - first) / first * 100, 1)
        weeks = (date.fromisoformat(s[-1][0]) - date.fromisoformat(s[0][0])).days // 7
        msg = f"{NAMES.get(m, m)} {pct:+g}% in {weeks} weeks (illustrative)" if abs(pct) > ALERT_PCT else ""
        out.append({"material": m, "price_eur_t": last, "change_pct": pct, "alert": msg})
    return sorted(out, key=lambda r: -abs(r["change_pct"]))


WB_PAGE = "https://www.worldbank.org/en/research/commodity-markets"
WB_FILE = ("https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/"
           "CMO-Historical-Data-Monthly.xlsx")  # used if the link cannot be read from WB_PAGE
WB_CSV = os.path.join(D, "worldbank_prices.csv")
# Pink Sheet series -> (our materials whose cost it drives, why); an assumption, shown with the figure
DRIVERS = {
    "Crude oil, Brent": (["M_NAPH", "M_ETH", "M_PE100", "M_PP"],
                         "naphtha is refined from crude oil and cracked into ethylene, the feedstock of PE and PP"),
    "Natural gas, Europe": (["M_ETH", "M_CL2", "M_PVC"],
                            "energy for European crackers and for the chlorine electrolysis behind PVC"),
}
MONTHS = 24  # snapshot length


def _xlsx_rows(blob: bytes, sheet: str) -> list[dict]:
    """Rows of one sheet as {column letter: text} (stdlib only; openpyxl is not a dependency)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    z = zipfile.ZipFile(io.BytesIO(blob))
    shared = ["".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t"))
              for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns)]
    rid = next(s.get(rel) for s in ET.fromstring(z.read("xl/workbook.xml")).find("m:sheets", ns) if s.get("name") == sheet)
    target = next(r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")) if r.get("Id") == rid)
    rows = []
    for r in ET.fromstring(z.read("xl/" + target.lstrip("/").removeprefix("xl/"))).find("m:sheetData", ns):
        row = {}
        for c in r:
            v = c.find("m:v", ns)
            if v is not None:
                row[re.match(r"[A-Z]+", c.get("r")).group(0)] = shared[int(v.text)] if c.get("t") == "s" else v.text
        rows.append(row)
    return rows


def refresh_worldbank(path: str | None = None) -> int:
    """Download the Pink Sheet (or read a local copy) and write the last MONTHS months of DRIVERS to WB_CSV."""
    if path:
        with open(path, "rb") as f:
            blob = f.read()
    else:
        try:
            page = urllib.request.urlopen(WB_PAGE, timeout=15).read().decode("utf-8", "replace")
            url = re.search(r'https://[^"\']+CMO-Historical-Data-Monthly\.xlsx', page).group(0)
        except Exception:
            url = WB_FILE
        blob = urllib.request.urlopen(url, timeout=60).read()
    rows = _xlsx_rows(blob, "Monthly Prices")
    head = next(i for i, r in enumerate(rows) if "Crude oil, Brent" in r.values())
    cols = {name: (col, rows[head + 1].get(col, "").strip("()")) for col, name in rows[head].items() if name in DRIVERS}
    data = [r for r in rows if re.fullmatch(r"\d{4}M\d{2}", r.get("A", ""))][-MONTHS:]
    with open(WB_CSV, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["month", "commodity", "unit", "value", "source"])
        for r in data:
            for name, (col, unit) in cols.items():
                w.writerow([r["A"].replace("M", "-"), name, unit, round(float(r[col]), 2),
                            "World Bank Commodity Price Data (Pink Sheet), monthly"])
    return len(data)


def market_indicators() -> list[dict]:
    """Latest World Bank price per cost driver with its 3- and 12-month change; [] if there is no snapshot.
    alert: a message if |3-month change| >= 10% or |12-month change| >= 20%, else ""."""
    series = defaultdict(list)
    try:
        with open(WB_CSV) as f:
            for r in csv.DictReader(f):
                series[r["commodity"]].append(r)
    except FileNotFoundError:
        return []
    out = []
    for name, rs in series.items():
        rs.sort(key=lambda r: r["month"])
        v = [float(r["value"]) for r in rs]
        pct = lambda n: round((v[-1] - v[-1 - n]) / v[-1 - n] * 100, 1) if len(v) > n else None  # noqa: E731
        m3, m12 = pct(3), pct(12)
        big = [f"{c:+g}% in {n} months" for c, n, lim in ((m3, 3, 10), (m12, 12, 20)) if c is not None and abs(c) >= lim]
        drives, why = DRIVERS.get(name, ([], ""))
        out.append({"commodity": name, "unit": rs[-1]["unit"], "month": rs[-1]["month"], "price": v[-1],
                    "change_3m_pct": m3, "change_12m_pct": m12, "alert": f"{name} " + ", ".join(big) if big else "",
                    "drives": drives, "why": why, "source": rs[-1]["source"]})
    return out


if __name__ == "__main__":  # python3 -m backend.prices [local CMO-Historical-Data-Monthly.xlsx]
    print(f"{refresh_worldbank(sys.argv[1] if len(sys.argv) > 1 else None)} months written to {WB_CSV}")
