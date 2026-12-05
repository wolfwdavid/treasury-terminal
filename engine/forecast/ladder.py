"""T-bill ladder sized against the per-week P5 cash path (SPEC 4g, CRITIQUE c6/c7).

A leg of k weeks bought at the start of week 1 locks its cash for weeks 1..k and returns face at maturity
(Monday of week k+1). Amounts are cash invested; face = amount / price * 100.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from engine.forecast.twcf import load_policy

ROUND_TO = 10_000


def _buffer(fc: dict) -> float:
    return max(fc["buffer"], -min(0.0, fc["cash_at_risk"]))


def _weeks(tenor) -> int:
    """'13w' | 'TBILL_13W' | 13 -> 13; MMF / DEPOSIT (same-day liquidity) -> 0."""
    if isinstance(tenor, (int, np.integer)):
        return int(tenor)
    m = re.search(r"(\d+)\s*w", str(tenor), re.I)
    return int(m.group(1)) if m else 0


def _locked(legs: list[dict], n_weeks: int) -> np.ndarray:
    """Cash locked at the end of each week t=1..n (legs maturing after week t)."""
    lock = np.zeros(n_weeks)
    for leg in legs:
        k = int(leg.get("weeks") or _weeks(leg["tenor"]))
        lock[:min(k, n_weeks)] += float(leg["amount"])
    return lock


def evaluate_ladder(legs: list[dict], fc: dict, policy: dict | None = None) -> dict:
    """Check ANY proposed set of legs against the per-week P5 path: P5_t - locked_t >= buffer in every week where
    cash is locked. Weeks whose P5 is below the buffer even with nothing invested are reported, not blamed on the
    ladder (they block only legs still locked in that week)."""
    p5 = np.array([w["p5"] for w in fc["weeks"]])
    locked = _locked(legs, len(p5))
    head = p5 - locked - _buffer(fc)
    scored = np.where(locked > 0, head, np.inf)
    worst = int(np.argmin(scored)) if np.isfinite(scored).any() else int(np.argmin(head))
    short = float(max(0.0, -scored[worst])) if np.isfinite(scored[worst]) else 0.0
    out = {"ok": short <= 1.0, "worst_week": worst + 1, "shortfall": short, "buffer": _buffer(fc),
           "baseline_breach_weeks": [int(t) + 1 for t in np.flatnonzero(p5 < _buffer(fc))]}
    if fc.get("paths") is not None:
        out["p_breach"] = _p_breach(legs, fc)
    return out


def _p_breach(legs, fc) -> float:
    paths = fc["paths"]
    return float(((paths - _locked(legs, paths.shape[1])[None, :]) < _buffer(fc)).any(axis=1).mean())


def recommend_ladder(fc: dict, market, policy: dict | None = None) -> dict:
    policy = load_policy(policy)
    B = _buffer(fc)
    p5 = np.array([w["p5"] for w in fc["weeks"]])
    F = p5 - B
    allowed = {_weeks(i) for i in policy["allowed_instruments"] if i.startswith("TBILL")}
    tenors = sorted((k for k in (_weeks(t) for t in market["tbills"])
                     if k in allowed and k <= min(policy["max_tenor_weeks"], len(F))), reverse=True)
    cap_leg, budget = policy["max_single_action_usd"], policy["daily_agent_limit_usd"]
    r_dep365 = policy["deposit_rate"] * 365 / 360                     # deposit quoted act/360 -> 365 basis
    effr365 = market["rates"].get("EFFR", np.nan) / 100 * 365 / 360
    start = pd.Timestamp(fc["weeks"][0]["week_start"])

    legs, placed = [], 0.0
    for k in tenors:                                                   # longest tenor first
        L_k = F[:k].min()                                              # L_k = min_{t<=k} (P5_t - B)
        amt = np.floor(max(0.0, min(L_k - placed, cap_leg, budget - placed)) / ROUND_TO) * ROUND_TO
        if amt <= 0:
            continue
        q = market["tbills"][f"{k}w"]
        days = 7 * k
        price = 100 * (1 - q["bdr"] / 100 * days / 360)
        legs.append({"tenor": f"{k}w", "weeks": k, "amount": float(amt), "face": float(amt / price * 100),
                     "bdr": q["bdr"], "cey": q["cey"], "price": float(price),
                     "maturity": (start + pd.Timedelta(days=days)).date().isoformat(),
                     "pickup_usd": float(amt * (q["cey"] / 100 - r_dep365) * days / 365),
                     "spread_vs_effr_bp": float((q["cey"] / 100 - effr365) * 1e4)})
        placed += amt

    out = {"legs": legs, "total": float(placed), "buffer": B, "pickup_usd": float(sum(l["pickup_usd"] for l in legs)),
           "deposit_rate": policy["deposit_rate"], "basis": "per-week P5"}
    if fc.get("paths") is not None:
        out["p_breach"] = _p_breach(legs, fc)
    return out
