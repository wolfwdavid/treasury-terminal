"""M4 trend detection: per-customer CUSUM + Theil-Sen on days late, weekly DSO/BPDSO/ADD with rolling z-scores."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import theilslopes

from engine.contracts import ASOF, BAD_DEBT_AGE_DAYS, GRACE_DAYS

BASELINE_MONTHS = 12
MIN_BASELINE = 8          # customers with fewer baseline invoices are skipped (thin history)
K_SIGMA, H_SIGMA = 0.5, 5.0
SLOPE_N, SLOPE_WATCH = 8, 1.0   # Theil-Sen over last 8 invoices; > +1 d/invoice = watch
ROLL_N = 6
DSO_WEEKS, Z_WINDOW, Z_FLAG = 52, 13, 2.0


def _cusum(x: np.ndarray, sigma: float) -> tuple[np.ndarray, np.ndarray]:
    """Two-sided tabular CUSUM on standardised-by-sigma deviations (x already centred on the baseline mean)."""
    hi, lo = np.zeros(len(x)), np.zeros(len(x))
    s_hi = s_lo = 0.0
    for i, v in enumerate(x):
        s_hi = max(0.0, s_hi + v - K_SIGMA * sigma)
        s_lo = max(0.0, s_lo - v - K_SIGMA * sigma)
        hi[i], lo[i] = s_hi, s_lo
    return hi, lo


def _first(mask: np.ndarray) -> int | None:
    idx = np.flatnonzero(mask)
    return int(idx[0]) if len(idx) else None


def customer_trends(ledger, asof: str = ASOF) -> list[dict]:
    inv, cust = ledger["invoices"], ledger["customers"].set_index("customer_id")
    asof_ts = pd.Timestamp(asof)
    start = asof_ts - pd.DateOffset(months=24)
    paid = inv[inv.paid_date.notna() & ~inv.disputed].copy()
    paid["dl"] = (paid.paid_date - paid.due_date).dt.days.astype(float)
    paid["month"] = paid.issue_date.dt.to_period("M")
    # remove portfolio-wide monthly moves (macro shocks, quarter-end) so CUSUM sees customer-specific drift
    paid["adj"] = paid.dl - paid.groupby("month").dl.transform("mean")
    baseline_end = start + pd.DateOffset(months=BASELINE_MONTHS)

    out = []
    for cid, g in paid.sort_values("issue_date", kind="stable").groupby("customer_id", sort=True):
        base = g.issue_date < baseline_end
        if base.sum() < MIN_BASELINE:
            continue
        mu0, sd0 = g.adj[base].mean(), max(g.adj[base].std(ddof=1), 1.0)  # floor: near-constant payers
        n0 = int(base.sum())
        hi, lo = _cusum((g.adj[~base] - mu0).to_numpy(), sd0)
        cusum = np.concatenate([np.zeros(n0), hi])
        alarm = _first(hi > H_SIGMA * sd0)
        alarm_idx = None if alarm is None else n0 + alarm
        improving = _first(lo > H_SIGMA * sd0) is not None

        dl = g.dl.to_numpy()
        ontime = pd.Series(dl <= GRACE_DAYS).rolling(ROLL_N, min_periods=ROLL_N).mean().to_numpy()
        below = ontime < 0.5
        drop = _first(below[n0:] & ~below[n0 - 1:-1])  # first post-baseline crossing from >=50% to <50%
        drop_idx = None if drop is None else n0 + drop
        lead = None if alarm_idx is None or drop_idx is None else drop_idx - alarm_idx
        tail = dl[-SLOPE_N:]
        slope = float(theilslopes(tail, np.arange(len(tail)))[0]) if len(tail) >= 3 else 0.0

        if alarm_idx is not None:
            status = "alarm"
        elif improving or slope < -SLOPE_WATCH:
            status = "improving"
        elif slope > SLOPE_WATCH or hi[-1] > H_SIGMA * sd0 / 2:
            status = "watch"
        else:
            status = "ok"
        out.append({
            "customer_id": cid, "name": str(cust.at[cid, "name"]), "status": status,
            "alarm_idx": alarm_idx, "slope": round(slope, 3),
            "cusum": [round(v / sd0, 3) for v in cusum],   # in sigma units; threshold = H_SIGMA
            "threshold": H_SIGMA, "baseline_n": n0, "mu0": round(float(g.dl[base].mean()), 2),
            "days_late": [int(v) for v in dl],
            "issue_dates": g.issue_date.dt.strftime("%Y-%m-%d").tolist(),
            "ontime_roll": [None if np.isnan(v) else round(float(v), 3) for v in ontime],
            "ontime_drop_idx": drop_idx, "lead_invoices": lead,
        })
    return out


def dso_series(ledger, asof: str = ASOF, weeks: int = DSO_WEEKS) -> tuple[list[dict], list[dict]]:
    """Weekly DSO = AR/sales90*90, BPDSO = not-yet-due AR/sales90*90, ADD = DSO-BPDSO. USD at issue FX (fixed).
    AR excludes invoices older than BAD_DEBT_AGE_DAYS (written off), else never-paid items pile up and DSO drifts."""
    inv = ledger["invoices"]
    asof_ts = pd.Timestamp(asof)
    ends = [asof_ts - pd.Timedelta(days=7 * k) for k in range(weeks + Z_WINDOW - 1, -1, -1)]
    issue, due, paid, amt = inv.issue_date.values, inv.due_date.values, inv.paid_date.values, inv.amount_usd.to_numpy()
    rows = []
    for d in ends:
        d64 = np.datetime64(d)
        open_ = (issue <= d64) & ~(paid <= d64) & (issue > d64 - np.timedelta64(BAD_DEBT_AGE_DAYS, "D"))  # NaT -> open; >120d written off
        ar, cur_ar = amt[open_].sum(), amt[open_ & (due >= d64)].sum()
        sales = amt[(issue > d64 - np.timedelta64(90, "D")) & (issue <= d64)].sum()
        receipts = amt[(paid > d64 - np.timedelta64(7, "D")) & (paid <= d64)].sum()
        dso, bpdso = ar / sales * 90 if sales else np.nan, cur_ar / sales * 90 if sales else np.nan
        rows.append({"week_start": (d - pd.Timedelta(days=6)).strftime("%Y-%m-%d"), "dso": dso, "bpdso": bpdso,
                     "add": dso - bpdso, "receipts": receipts})
    df = pd.DataFrame(rows)
    zflags = []
    for col in ("dso", "receipts"):
        prior = df[col].shift(1).rolling(Z_WINDOW, min_periods=Z_WINDOW)   # z vs the previous 13 weeks
        df[f"z_{col}"] = (df[col] - prior.mean()) / prior.std()
    df = df.iloc[Z_WINDOW:].reset_index(drop=True)
    for col in ("dso", "receipts"):
        for _, r in df[df[f"z_{col}"].abs() > Z_FLAG].iterrows():
            zflags.append({"week_start": r.week_start, "metric": col, "value": round(float(r[col]), 2),
                           "z": round(float(r[f"z_{col}"]), 2)})
    out = [{"week_start": r.week_start, "dso": round(r.dso, 2), "bpdso": round(r.bpdso, 2), "add": round(r.add, 2),
            "z": None if pd.isna(r.z_dso) else round(r.z_dso, 2), "receipts": round(r.receipts, 2),
            "z_receipts": None if pd.isna(r.z_receipts) else round(r.z_receipts, 2)} for r in df.itertuples()]
    return out, zflags


def detect_all(ledger, market_json: dict | None = None, asof: str = ASOF) -> dict:
    dso, zflags = dso_series(ledger, asof)
    return {"customers": customer_trends(ledger, asof), "dso": dso, "zflags": zflags,
            "market_trends": (market_json or {}).get("trends", {})}
