"""Live market data (SPEC 3a): NY Fed, Treasury bills, FRED, Frankfurter.

Each source: live fetch -> cache raw to data/raw/ ; on failure parse the cached raw ; else take that piece from
data/snapshots/market_snapshot.json. `ok` = live fetch worked this run. `stale` = business-day age of the
observation date > policy.max_data_staleness_bdays (a snapshot fallback is NOT stale by itself).

Extra key beyond contracts.MarketData: `sofr_hist` = [{date, rate}] last ~30 SOFR prints (for the sparkline).
"""
from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
from scipy.stats import theilslopes

from engine.contracts import MarketData

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw"
SNAPSHOT_PATH = ROOT / "data" / "snapshots" / "market_snapshot.json"
POLICY_PATH = ROOT / "policy.json"
HEADERS = {"User-Agent": "curl/8.0"}  # FRED stalls on browser-like UAs; a plain client UA is answered instantly
TENORS = {"4w": 4, "8w": 8, "13w": 13, "26w": 26, "52w": 52}
FX_CCYS = ["EUR", "GBP", "JPY"]


def _today() -> date:
    return date.today()


def _urls(today: date) -> dict[str, tuple[str, str, str]]:
    """key -> (label, url, raw-file extension)."""
    y, fred = today.year, "https://fred.stlouisfed.org/graph/fredgraph.csv?id="
    return {
        "nyfed_rates": ("NY Fed SOFR/EFFR/OBFR", "https://markets.newyorkfed.org/api/rates/all/latest.json", "json"),
        "nyfed_sofr30": ("NY Fed SOFR 30d", "https://markets.newyorkfed.org/api/rates/secured/sofr/last/30.json", "json"),
        "tbills": ("US Treasury bill rates", "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                   f"daily-treasury-rates.csv/{y}/all?type=daily_treasury_bill_rates&field_tdr_date_value={y}&page&_format=csv", "csv"),
        "fred_DTB3": ("FRED DTB3", fred + "DTB3", "csv"),
        "fred_DTB4WK": ("FRED DTB4WK", fred + "DTB4WK", "csv"),
        "fred_DFF": ("FRED DFF", fred + "DFF", "csv"),
        "fx_latest": ("Frankfurter FX spot", "https://api.frankfurter.dev/v1/latest?base=USD&symbols=EUR,GBP,JPY", "json"),
        "fx_hist": ("Frankfurter FX 1y", f"https://api.frankfurter.dev/v1/{today - timedelta(days=365)}..?base=USD&symbols=EUR,GBP,JPY", "json"),
    }


def _tbill_xml_url(today: date) -> str:
    return ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
            f"?data=daily_treasury_bill_rates&field_tdr_date_value_month={today:%Y%m}")


# ---------------------------------------------------------------- parsers: raw text -> (piece, data_date)
def _p_nyfed_rates(txt):
    refs = {r["type"]: r for r in json.loads(txt)["refRates"] if "percentRate" in r}
    rates = {k: float(refs[k]["percentRate"]) for k in ("SOFR", "EFFR", "OBFR")}
    return {"rates": rates}, max(refs[k]["effectiveDate"] for k in rates)


def _p_sofr30(txt):
    rows = sorted((r["effectiveDate"], float(r["percentRate"])) for r in json.loads(txt)["refRates"])
    return {"sofr_hist": [{"date": d, "rate": v} for d, v in rows]}, rows[-1][0]


def _p_tbills_csv(txt):
    df = pd.read_csv(io.StringIO(txt))
    df["Date"] = pd.to_datetime(df["Date"], format="%m/%d/%Y")
    df = df.sort_values("Date", ascending=False)
    out, dates = {}, []
    for key, wk in TENORS.items():
        bdr = next((c for c in df.columns if re.search(rf"\b{wk} WEEKS? BANK DISCOUNT", c, re.I)), None)
        cey = next((c for c in df.columns if re.search(rf"\b{wk} WEEKS? COUPON EQUIVALENT", c, re.I)), None)
        if not (bdr and cey):
            continue
        row = df.dropna(subset=[bdr, cey]).head(1)
        if len(row):
            out[key] = {"bdr": float(row[bdr].iloc[0]), "cey": float(row[cey].iloc[0])}
            dates.append(row["Date"].iloc[0])
    return {"tbills": out}, max(dates).date().isoformat()


def _p_tbills_xml(txt):
    best = None
    for props in ET.fromstring(txt).iter():
        if not props.tag.endswith("properties"):
            continue
        f = {el.tag.split("}")[-1]: (el.text or "").strip() for el in props}
        if best is None or f.get("INDEX_DATE", "") > best.get("INDEX_DATE", ""):
            best = f
    out = {}
    for key, wk in TENORS.items():
        b, c = best.get(f"ROUND_B1_CLOSE_{wk}WK_2"), best.get(f"ROUND_B1_YIELD_{wk}WK_2")
        if b and c:
            out[key] = {"bdr": float(b), "cey": float(c)}
    return {"tbills": out}, best["INDEX_DATE"][:10]


def _p_fred(txt):
    df = pd.read_csv(io.StringIO(txt))
    df.columns = ["date", df.columns[1]]
    s = pd.to_numeric(df.set_index(pd.to_datetime(df["date"]))[df.columns[1]], errors="coerce").dropna()
    s = s[s.index >= s.index.max() - pd.DateOffset(years=2)]
    return {"series": s}, s.index.max().date().isoformat()


def _p_fx_latest(txt):
    d = json.loads(txt)
    r = {c: float(d["rates"][c]) for c in FX_CCYS}  # ccy per 1 USD
    spot = {c: 1.0 / r[c] for c in FX_CCYS} | {"USD": 1.0}
    pairs = {"EURUSD": 1.0 / r["EUR"], "GBPUSD": 1.0 / r["GBP"], "USDJPY": r["JPY"]}
    return {"fx_spot": spot, "fx_pairs": pairs}, d["date"]


def _p_fx_hist(txt):
    d = json.loads(txt)
    df = pd.DataFrame.from_dict(d["rates"], orient="index")[FX_CCYS].astype(float)
    df.index = pd.to_datetime(df.index)
    df.index.name = "date"
    return {"fx_hist": (1.0 / df).sort_index()}, df.index.max().date().isoformat()


PARSERS = {"nyfed_rates": _p_nyfed_rates, "nyfed_sofr30": _p_sofr30, "tbills": _p_tbills_csv,
           "fred_DTB3": _p_fred, "fred_DTB4WK": _p_fred, "fred_DFF": _p_fred,
           "fx_latest": _p_fx_latest, "fx_hist": _p_fx_hist}


# ---------------------------------------------------------------- fetching
def _get(client: httpx.Client, url: str) -> str:
    r = client.get(url)
    r.raise_for_status()
    return r.text


def _fetch_one(client, key, url, ext, today):
    """-> (piece|None, data_date|None, ok). Live -> cache raw; else parse cached raw."""
    raw_path = RAW_DIR / f"{key}.{ext}"
    try:
        txt = _get(client, url)
        try:
            piece, dd = PARSERS[key](txt)
        except Exception:
            if key != "tbills":
                raise
            txt = _get(client, _tbill_xml_url(today))  # CSV layout changed -> XML feed
            raw_path = RAW_DIR / "tbills.xml"
            piece, dd = _p_tbills_xml(txt)
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(txt, encoding="utf-8")
        return piece, dd, True
    except Exception:
        for p in (raw_path, RAW_DIR / "tbills.xml") if key == "tbills" else (raw_path,):
            try:
                piece, dd = (_p_tbills_xml if p.suffix == ".xml" else PARSERS[key])(p.read_text(encoding="utf-8"))
                return piece, dd, False
            except Exception:
                continue
        return None, None, False


def _bday_age(data_date: str, today: date) -> int:
    return int(np.busday_count(date.fromisoformat(data_date[:10]), today))


def load_snapshot(path: Path = SNAPSHOT_PATH) -> dict:
    snap = json.loads(Path(path).read_text(encoding="utf-8"))
    for k in ("fx_hist", "rate_hist"):
        snap[k] = pd.DataFrame(snap[k]).assign(date=lambda d: pd.to_datetime(d["date"])).set_index("date")
    return snap


def fetch_all(timeout: float = 8.0) -> MarketData:
    today = _today()
    urls = _urls(today)
    now = datetime.now().isoformat(timespec="seconds")
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=HEADERS) as client, \
            ThreadPoolExecutor(max_workers=len(urls)) as pool:
        futs = {k: pool.submit(_fetch_one, client, k, u, ext, today) for k, (_, u, ext) in urls.items()}
        res = {k: f.result() for k, f in futs.items()}

    snap = None
    def from_snapshot(field):
        nonlocal snap
        snap = snap or load_snapshot()
        return snap[field]

    def snap_date(key):
        return next((s["data_date"] for s in from_snapshot("sources") if s["key"] == key), from_snapshot("asof"))

    max_age = json.loads(POLICY_PATH.read_text())["max_data_staleness_bdays"]
    out, sources = {}, []

    def source(key, label, ok, dd):
        sources.append({"key": key, "label": label, "ok": ok, "stale": _bday_age(dd, today) > max_age,
                        "fetched_at": now, "data_date": dd})

    for key, fields in [("nyfed_rates", ["rates"]), ("nyfed_sofr30", ["sofr_hist"]), ("tbills", ["tbills"]),
                        ("fx_latest", ["fx_spot", "fx_pairs"]), ("fx_hist", ["fx_hist"])]:
        piece, dd, ok = res[key]
        if piece is None:
            piece, dd = {f: from_snapshot(f) for f in fields}, snap_date(key)
        out.update(piece)
        source(key, urls[key][0], ok, dd)

    # FRED: three series -> one rate_hist frame / one source row
    cols, oks, dds = {}, [], []
    for s in ("DTB3", "DTB4WK", "DFF"):
        piece, dd, ok = res[f"fred_{s}"]
        cols[s] = piece["series"] if piece else from_snapshot("rate_hist")[s].dropna()
        oks.append(ok)
        dds.append(dd or snap_date("fred_hist"))
    out["rate_hist"] = pd.DataFrame(cols).rename_axis("date")
    source("fred_hist", "FRED T-bill/Fed funds history", all(oks), min(dds))

    return MarketData(asof=max(s["data_date"] for s in sources), rates=out["rates"], tbills=out["tbills"],
                      fx_spot=out["fx_spot"], fx_pairs=out["fx_pairs"], fx_hist=out["fx_hist"],
                      rate_hist=out["rate_hist"], sources=sources, sofr_hist=out["sofr_hist"])


# ---------------------------------------------------------------- serialisation
def _records(df: pd.DataFrame) -> list[dict]:
    d = df.reset_index()
    d["date"] = d["date"].dt.strftime("%Y-%m-%d")
    return json.loads(d.to_json(orient="records"))


def save_snapshot(market: MarketData, path: Path = SNAPSHOT_PATH) -> None:
    """Offline fallback: the full MarketData with DataFrames as records."""
    snap = {k: v for k, v in market.items() if k not in ("fx_hist", "rate_hist")}
    snap["fx_hist"], snap["rate_hist"] = _records(market["fx_hist"]), _records(market["rate_hist"])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(snap, indent=1), encoding="utf-8")


def _trend(s: pd.Series, per_month_bp, flat_bp: float) -> dict:
    s = s.dropna().tail(60)
    x = (s.index - s.index[0]).days.to_numpy(dtype=float)
    slope = theilslopes(s.to_numpy(), x)[0]  # units per calendar day
    bp = float(per_month_bp(slope, s.iloc[-1]))
    return {"slope_bp_per_month": round(bp, 2), "dir": "flat" if abs(bp) < flat_bp else ("up" if bp > 0 else "down")}


def to_json(market: MarketData) -> dict:
    """Snapshot 'market' block: no DataFrames; sparklines + Theil-Sen trends.
    DTB3 slope = rate bp/month; EURUSD slope = relative move in bp of the level per month."""
    dtb3, eur = market["rate_hist"]["DTB3"].dropna(), market["fx_hist"]["EUR"].dropna()
    return {
        "asof": market["asof"], "rates": market["rates"], "tbills": market["tbills"],
        "fx_spot": market["fx_spot"], "fx_pairs": market["fx_pairs"],
        "spark": {"SOFR": [r["rate"] for r in market.get("sofr_hist", [])][-30:],
                  "DTB3": [round(v, 4) for v in dtb3.tail(60)],
                  "EURUSD": [round(v, 6) for v in eur.tail(60)]},
        "trends": {"DTB3": _trend(dtb3, lambda m, lvl: m * 100 * 30.4375, 2.0),
                   "EURUSD": _trend(eur, lambda m, lvl: m / lvl * 1e4 * 30.4375, 25.0)},
    }


if __name__ == "__main__":  # `uv run python -m engine.data.market` refreshes the offline snapshot
    m = fetch_all()
    for s in m["sources"]:
        print(f"{s['key']:14} ok={s['ok']!s:5} stale={s['stale']!s:5} data_date={s['data_date']}")
    if all(s["ok"] for s in m["sources"]):
        save_snapshot(m)
        print("saved", SNAPSHOT_PATH)
    print(json.dumps(to_json(m)["trends"]), m["tbills"], m["fx_pairs"])
