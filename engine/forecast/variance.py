"""Forecast-vs-actual backtest (SPEC 4f as amended): the deterministic forecast made at asof - N weeks on the
ledger truncated to that date, compared with what actually happened up to asof.

Receipt variance is split by invoice: open AR at the forecast date is pure TIMING (the invoice existed, only
its pay date was uncertain); invoices issued after it are VOLUME (new billing and its collection).
History FX is fixed in the ledger, so the FX term is zero and omitted.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import ASOF
from engine.forecast.twcf import bucket, deterministic


def truncate(ledger, t0) -> dict:
    """Ledger as it looked at t0: later invoices dropped, later payments reopened, cash at t0."""
    t0 = pd.Timestamp(t0)
    inv = ledger["invoices"]
    inv = inv[inv.issue_date <= t0].copy()
    inv.loc[inv.paid_date > t0, "paid_date"] = pd.NaT
    hist = ledger["cash_history"]
    out = {**ledger, "invoices": inv, "opening_cash": float(hist[hist.date <= t0].balance_usd.iloc[-1]),
           "cash_history": hist[hist.date <= t0]}
    if "vendor_invoices" in ledger:
        vi = ledger["vendor_invoices"]
        vi = vi[vi.invoice_date <= t0].copy()
        vi.loc[vi.paid_date > t0, "paid_date"] = pd.NaT
        vi["status"] = np.where(vi.paid_date.notna(), "paid", "open")
        out["vendor_invoices"] = vi
    if "pos_sales" in ledger:
        out["pos_sales"] = ledger["pos_sales"][ledger["pos_sales"].date <= t0]
    return out


def backtest(ledger, ttp, asof=ASOF, lookback_weeks: int = 4) -> dict:
    asof = pd.Timestamp(asof)
    t0 = asof - pd.Timedelta(weeks=lookback_weeks)
    inv = ledger["invoices"]
    fx = inv.groupby("currency").fx_rate_at_issue.last().to_dict()
    det = deterministic(truncate(ledger, t0), ttp, t0, fx, horizon_end=(asof - t0).days, weeks=lookback_weeks)
    edges, W = det["edges"], lookback_weeks

    def by_week(days, amounts) -> np.ndarray:
        w = bucket(np.asarray(days, float), edges)
        return np.bincount(w[w >= 0], np.asarray(amounts, float)[w >= 0], W)

    paid = inv[(inv.paid_date > t0) & (inv.paid_date <= asof)]
    days = (paid.paid_date - t0).dt.days
    was_open = paid.issue_date <= t0                                    # issued before t0, unpaid at t0
    act_ar = by_week(days[was_open], paid.amount_usd[was_open])
    act_new = by_week(days[~was_open], paid.amount_usd[~was_open])
    pay = ledger["payables"]
    pay = pay[(pay.due_date > t0) & (pay.due_date <= asof)]
    pdays = (pay.due_date - t0).dt.days

    fc_r, act_r = det["receipts"], act_ar + act_new
    weeks = [{"week_start": det["starts"][w].date().isoformat(), "forecast": float(fc_r[w]), "actual": float(act_r[w]),
              "variance": float(act_r[w] - fc_r[w]),
              "pct": float((act_r[w] - fc_r[w]) / fc_r[w]) if fc_r[w] else 0.0} for w in range(W)]

    cats = [("AR open at forecast date", det["receipts_ar"].sum(), act_ar.sum()),
            ("New billing collected", det["receipts_new"].sum(), act_new.sum())]
    for c in sorted(set(det["disb_cat"].index) | set(pay.category)):
        f = det["disb_cat"].loc[c].sum() if c in det["disb_cat"].index else 0.0
        m = (pay.category == c).to_numpy()
        cats.append((f"Paid: {c}", f, by_week(pdays[m], pay.amount_usd[m]).sum()))
    by_category = [{"category": c, "forecast": float(f), "actual": float(a), "variance": float(a - f)} for c, f, a in cats]

    timing, volume = act_ar.sum() - det["receipts_ar"].sum(), act_new.sum() - det["receipts_new"].sum()
    A = act_r.sum()
    return {
        "asof_forecast": t0.date().isoformat(),
        "weeks": weeks,
        "by_category": by_category,
        "wape": float(np.abs(act_r - fc_r).sum() / A) if A else 0.0,
        "bias": float((act_r - fc_r).sum() / A) if A else 0.0,
        "waterfall": [{"label": "Forecast receipts", "value": float(fc_r.sum())},
                      {"label": "Timing (open AR)", "value": float(timing)},
                      {"label": "Volume (new billing)", "value": float(volume)},
                      {"label": "Actual receipts", "value": float(A)}],
    }
