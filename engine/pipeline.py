"""Precompute: ledger + live market -> scores -> forecast/ladder -> risk -> trends -> alerts/delta -> out/snapshot.json.

`uv run python -m engine.pipeline` prints timing and the headline KPIs.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from engine.ap.schedule import to_json as ap_json
from engine.contracts import ASOF, SEED
from engine.data.generator import generate
from engine.data.market import fetch_all, to_json
from engine.forecast.collections import collections
from engine.forecast.fx import fx_risk
from engine.forecast.ladder import recommend_ladder
from engine.forecast.montecarlo import _dq_critical, forecast_13w
from engine.forecast.sales import detect_sales_trends
from engine.forecast.twcf import load_policy
from engine.forecast.variance import backtest, truncate
from engine.quality import run_checks
from engine.quality.bench import OUT_PATH as BENCH_PATH
from engine.scoring.ensemble import score_open_book
from engine.scoring.survival import fit_ttp
from engine.trends.delta import diff, tier_alerts
from engine.trends.detect import detect_all

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0"
PRIOR_DAYS = 7


def out_dir() -> Path:
    return Path(os.environ.get("TT_OUT_DIR") or ROOT / "out")


def jsonable(x):
    """Recursively convert to plain JSON types: dates -> ISO str, NaN/inf -> None, numpy -> python."""
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, np.ndarray, pd.Series)):
        return [jsonable(v) for v in list(x)]
    if isinstance(x, pd.DataFrame):
        return [jsonable(r) for r in x.to_dict("records")]
    if x is None or x is pd.NaT:
        return None
    if isinstance(x, (pd.Timestamp, datetime)):
        return x.date().isoformat() if isinstance(x, pd.Timestamp) and x == x.normalize() else x.isoformat()
    if isinstance(x, np.generic):
        x = x.item()
    if isinstance(x, float):
        return None if not math.isfinite(x) else x
    return x


BENCH_FALLBACK = ROOT / "data" / "snapshots" / "quality_bench.json"


def market_refs(market) -> dict:
    """What the DQ checklist needs from the market block: USDA cutouts, FRED meat prices, sources, rates, FX."""
    meat = market.get("meat") or {}
    return {"usda_beef_choice_cwt": meat.get("beef_choice_cwt"), "usda_pork_cutout_cwt": meat.get("pork_cutout_cwt"),
            "report_date": meat.get("report_date"),
            "fred": {k: v.get("value") for k, v in (meat.get("fred") or {}).items()},
            "sources": market.get("sources", []), "rates": market.get("rates"), "tbills": market.get("tbills"),
            "fx_spot": market.get("fx_spot")}


def quality_block(ledger, market) -> tuple[dict, dict]:
    """Snapshot key 'quality' (checklist, gating, benchmark from out/ or the committed copy) + record scores."""
    q, rs = run_checks(ledger, market_refs(market))
    held = {ds: list(_dq_critical({"dq": rs}, ds)) for ds in rs}   # payment/forecast HOLD for critical DQ failures
    q["gating"]["held_ids"] = {ds: ids for ds, ids in held.items() if ids}
    b = next((json.loads(f.read_text(encoding="utf-8")) for f in (BENCH_PATH, BENCH_FALLBACK) if f.exists()), None)
    if b:
        q["benchmark"] = {"rows": b["rows"], "summary": b["summary"]}
    return q, rs


def _kpis(ledger, fc, ladder, metrics, trends, fx, payables, asof) -> dict:
    cash = float(ledger["opening_cash"])
    legs = ladder["legs"]
    dso = trends["dso"][-1] if trends["dso"] else {}
    disb = np.mean([w["disbursements"] for w in fc["weeks"]])
    return {
        "operating_cash": cash,
        "buffer": fc["buffer"],
        "idle_cash": cash - fc["buffer"],
        "investable": ladder["total"],
        "blended_yield": (sum(l["amount"] * l["cey"] for l in legs) / ladder["total"]) if ladder["total"] else 0.0,
        "cash_at_risk": fc["cash_at_risk"],
        "dso": dso.get("dso"), "bpdso": dso.get("bpdso"), "add": dso.get("add"),
        "coverage_weeks": cash / disb if disb else None,
        "low_conf_ar_share": metrics["low_conf_ar_share"],
        "fx_var95": fx["var95"],
        **_ap_kpis(payables),
        "pos_7d_sales": _pos_7d(ledger, asof),
    }


def _ap_kpis(payables: dict | None) -> dict:
    if not payables:
        return {}
    run = payables["runs"][0] if payables["runs"] else {}
    return {"next_payment_run_date": run.get("date"), "next_payment_run_usd": run.get("total_usd"),
            "ap_held_usd": payables["totals"]["held_usd"], "discount_savings_usd": payables["totals"]["discount_savings_usd"]}


def _pos_7d(ledger, asof) -> float | None:
    """Retail sales over the 7 days ending at asof."""
    if "pos_sales" not in ledger:
        return None
    p, t = ledger["pos_sales"], pd.Timestamp(asof)
    return float(p[(p.date > t - pd.Timedelta(days=7)) & (p.date <= t)].sales_usd.sum())


def _sales(pos: dict | None, ledger, asof) -> dict:
    """Snapshot key 'sales': POS forecast without the Monte Carlo paths, plus per-store trend flags."""
    if not pos:
        return {}
    return {"weekly": pos["weekly"], "daily": pos["daily"], "mape": pos["mape_backtest"],
            "baseline_mape": pos["mape_baseline"], "components": pos["components"],
            "store_trends": detect_sales_trends(ledger["pos_sales"], asof)}


def _compute(ledger, market, mjson, asof, policy, full: bool = True, quality: dict | None = None) -> dict:
    """One snapshot body (without alerts/delta). full=False skips the variance backtest (prior snapshot)."""
    scores, metrics, ttp = score_open_book(ledger, asof=asof)
    fc = forecast_13w(ledger, scores, ttp, market, asof=asof, policy=policy, n_paths=5000 if full else 2000)
    ladder = recommend_ladder(fc, market, policy)
    fc.pop("paths")
    sched, pos = fc.pop("ap_schedule"), fc.pop("pos")
    payables = None if sched is None else {**ap_json(sched), "hurdle_pct": sched.attrs["hurdle_pct"],
                                           "tbill_13w_cey": market["tbills"]["13w"]["cey"]}
    fx = fx_risk(ledger, scores, market, asof=asof)
    trends = detect_all(ledger, mjson, asof=str(pd.Timestamp(asof).date()))
    return {
        "asof": str(pd.Timestamp(asof).date()),
        "kpis": _kpis(ledger, fc, ladder, metrics, trends, fx, payables, asof),
        "market": mjson,
        "sources": market["sources"],
        "forecast": fc,
        # TTP refit as of the backtest date: the asof fit has already seen the payments being "forecast"
        "variance": backtest(ledger, fit_ttp(ledger["invoices"], pd.Timestamp(asof) - pd.Timedelta(weeks=4)),
                             asof=asof) if full else {},
        "scores": scores,
        "model_metrics": metrics,
        "trends": trends,
        "ladder": ladder,
        "fx": fx,
        "collections": collections(scores, market, ttp=ttp),
        "policy": policy,
        "payables": payables or {},
        "sales": _sales(pos, ledger, asof),
        **({"quality": quality} if quality else {}),
    }


def _prior_market_json(market, mjson, t0) -> dict:
    """Market block as it looked at t0: FX pairs from the daily history (rates/bills kept: no daily history for them)."""
    h = market["fx_hist"].dropna()
    h = h[h.index <= pd.Timestamp(t0)]
    if h.empty:
        return mjson
    r = h.iloc[-1]
    return {**mjson, "fx_pairs": {"EURUSD": float(r.EUR), "GBPUSD": float(r.GBP), "USDJPY": float(1 / r.JPY)}}


def run_all(asof: str = ASOF, write: bool = True, market=None, verbose: bool = False) -> dict:
    t = {"start": time.perf_counter()}
    lap = lambda k: t.__setitem__(k, time.perf_counter())  # noqa: E731
    policy = load_policy()
    ledger = generate(seed=SEED, asof=asof); lap("ledger")
    market = market or fetch_all(); lap("market")
    mjson = to_json(market)
    quality, ledger["dq"] = quality_block(ledger, market); lap("quality")  # ledger['dq'] gates training + AP holds

    t0 = pd.Timestamp(asof) - pd.Timedelta(days=PRIOR_DAYS)
    prior = jsonable(_compute(truncate(ledger, t0), market, _prior_market_json(market, mjson, t0), t0, policy, full=False))
    prior["alerts"], prior["delta"] = tier_alerts(prior), []
    lap("prior")

    snap = jsonable(_compute(ledger, market, mjson, asof, policy, quality=quality)); lap("current")
    snap["kpis"]["dq_score"], snap["kpis"]["dq_grade"] = quality["overall"]["score"], quality["overall"]["grade"]
    snap["alerts"] = jsonable(tier_alerts(snap, prior))
    snap["delta"] = jsonable(diff(prior, snap))
    snap["generated_at"] = datetime.now().isoformat(timespec="seconds")
    snap["version"] = VERSION + "-" + hashlib.sha1(
        json.dumps([asof, SEED, mjson["asof"], policy], sort_keys=True).encode()).hexdigest()[:10]
    prior["generated_at"], prior["version"] = snap["generated_at"], snap["version"]

    if write:
        out = out_dir()
        (out / "history").mkdir(parents=True, exist_ok=True)
        for s in (prior, snap):
            (out / "history" / f"snapshot_{s['asof']}.json").write_text(json.dumps(s), encoding="utf-8")
        tmp = out / "snapshot.json.tmp"
        tmp.write_text(json.dumps(snap), encoding="utf-8")
        tmp.replace(out / "snapshot.json")
        from engine.store import atlas
        if atlas.sync_snapshot(snap):
            lap("atlas")
    if verbose:
        keys = list(t)
        print("timing: " + ", ".join(f"{k} {t[k] - t[p]:.1f}s" for p, k in zip(keys, keys[1:]))
              + f", total {t[keys[-1]] - t['start']:.1f}s")
    return snap


if __name__ == "__main__":
    s = run_all(verbose=True)
    k = s["kpis"]
    m = lambda x: f"${x / 1e6:,.2f}M" if x is not None else "-"  # noqa: E731
    print(f"asof {s['asof']}  sources ok {sum(x['ok'] for x in s['sources'])}/{len(s['sources'])}")
    print(f"cash {m(k['operating_cash'])}  buffer {m(k['buffer'])}  idle {m(k['idle_cash'])}  "
          f"investable {m(k['investable'])}  cash@risk {m(k['cash_at_risk'])}  min_week {s['forecast']['min_week']}")
    print("ladder: " + ", ".join(f"{l['tenor']} {m(l['amount'])} @ {l['cey']:.2f}%" for l in s["ladder"]["legs"])
          + f"  pickup ${s['ladder']['pickup_usd']:,.0f}  p_breach {s['ladder'].get('p_breach')}")
    print(f"DSO {k['dso']}  low-conf AR {k['low_conf_ar_share']:.1%}  VaR95 {m(k['fx_var95'])}  "
          f"ens AUC {s['model_metrics']['ens']['auc']:.3f}")
    print(f"next run {k['next_payment_run_date']} {m(k['next_payment_run_usd'])}  AP held {m(k['ap_held_usd'])}  "
          f"discounts {m(k['discount_savings_usd'])}  POS 7d {m(k['pos_7d_sales'])}  POS MAPE {s['sales']['mape']:.1%}")
    q = s["quality"]
    print(f"data quality {q['overall']['score']} {q['overall']['grade']}  checks {q['overall']['n_checks']}  "
          f"critical fails {q['overall']['n_failed_critical']}  held {q['gating']['held_ids']}")
    print(f"alerts {len(s['alerts'])}  delta {len(s['delta'])}  scores {len(s['scores'])}  -> {out_dir() / 'snapshot.json'}")
