"""FX exposure and parametric VaR (SPEC 4h with CRITIQUE c4: full open AR, not AR x p_ens; no hedge proposal)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import ASOF

Z95, Z99, HORIZON_DAYS = 1.645, 2.326, 10  # HORIZON_DAYS = VaR holding period
# Exposure window: open AR is ~30-60 days of receipts, so net it only against AP due in the same window
# (netting against all future AP overstated EUR shorts). FORECAST_DAYS = the 13-week forecast window.
MATCH_DAYS, FORECAST_DAYS = 60, 91


def fx_risk(ledger, scores: pd.DataFrame, market, asof=ASOF) -> dict:
    """Net exposure per foreign ccy = open AR (scored book, bad debt already excluded) - AP due in (asof, asof+60d], at spot.

    Also per row: ap_13w_usd / net_13w_usd = open AR vs AP due in the 13-week forecast window (informational).
    VaR (on the matched net_usd) = z * sqrt(10) * sqrt(w' S w), S = cov of 1y daily log returns (USD per unit).
    """
    spot = market["fx_spot"]
    inv = ledger["invoices"].set_index("invoice_id")
    ar = inv.loc[scores.invoice_id].groupby("currency").amount.sum()
    pay, t0 = ledger["payables"], pd.Timestamp(asof)

    def ap_within(days):
        return pay[(pay.due_date > t0) & (pay.due_date <= t0 + pd.Timedelta(days=days))].groupby("currency").amount.sum()

    ap, ap13 = ap_within(MATCH_DAYS), ap_within(FORECAST_DAYS)
    hist = market["fx_hist"]
    ccys = [c for c in hist.columns if c != "USD" and (c in ar.index or c in ap13.index)]
    rets = np.log(hist[ccys].dropna()).diff().dropna()
    vol = rets.std() * np.sqrt(252)

    rows = []
    for c in ccys:
        ar_usd, ap_usd, ap13_usd = (float(s.get(c, 0.0) * spot[c]) for s in (ar, ap, ap13))
        rows.append({"ccy": c, "ar_usd": ar_usd, "ap_usd": ap_usd, "net_usd": ar_usd - ap_usd, "vol_ann": float(vol[c]),
                     "ap_13w_usd": ap13_usd, "net_13w_usd": ar_usd - ap13_usd})
    w = np.array([r["net_usd"] for r in rows])
    sigma = float(np.sqrt(w @ rets.cov().to_numpy() @ w)) if len(w) else 0.0
    return {"exposure": rows, "var95": float(Z95 * np.sqrt(HORIZON_DAYS) * sigma),
            "var99": float(Z99 * np.sqrt(HORIZON_DAYS) * sigma), "horizon_days": HORIZON_DAYS,
            "match_days": MATCH_DAYS}
