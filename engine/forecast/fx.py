"""FX exposure and parametric VaR (SPEC 4h with CRITIQUE c4: full open AR, not AR x p_ens; no hedge proposal)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import ASOF

Z95, Z99, HORIZON_DAYS = 1.645, 2.326, 10


def fx_risk(ledger, scores: pd.DataFrame, market, asof=ASOF) -> dict:
    """Net exposure per foreign ccy = open AR (scored book, bad debt already excluded) - scheduled open AP, at spot.

    VaR = z * sqrt(10) * sqrt(w' S w), S = covariance of 1y daily log returns (USD per unit), w = net USD exposure.
    """
    spot = market["fx_spot"]
    inv = ledger["invoices"].set_index("invoice_id")
    ar = inv.loc[scores.invoice_id].groupby("currency").amount.sum()
    pay = ledger["payables"]
    ap = pay[pay.due_date > pd.Timestamp(asof)].groupby("currency").amount.sum()
    hist = market["fx_hist"]
    ccys = [c for c in hist.columns if c != "USD" and (c in ar.index or c in ap.index)]
    rets = np.log(hist[ccys].dropna()).diff().dropna()
    vol = rets.std() * np.sqrt(252)

    rows = [{"ccy": c, "ar_usd": float(ar.get(c, 0.0) * spot[c]), "ap_usd": float(ap.get(c, 0.0) * spot[c]),
             "vol_ann": float(vol[c])} for c in ccys]
    for r in rows:
        r["net_usd"] = r["ar_usd"] - r["ap_usd"]
    w = np.array([r["net_usd"] for r in rows])
    sigma = float(np.sqrt(w @ rets.cov().to_numpy() @ w)) if len(w) else 0.0
    return {"exposure": rows, "var95": float(Z95 * np.sqrt(HORIZON_DAYS) * sigma),
            "var99": float(Z99 * np.sqrt(HORIZON_DAYS) * sigma), "horizon_days": HORIZON_DAYS}
