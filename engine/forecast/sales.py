"""Retail POS sales forecast -> daily sales bands and 13-week cash receipts (cash in, retail side).

Model: log1p(total daily sales) ~ day-of-week dummies + US holiday/pre-holiday flags + annual Fourier (k=3)
+ linear trend, fit by least squares. Bands: residual bootstrap in 7-day blocks. Sales become cash receipts
via the settlement lag observed in the data (cash same day, card T+k business days). Weeks follow twcf.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import HORIZON_WEEKS
from engine.forecast.twcf import bucket, week_edges

DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
HOLIDAYS = ["thanksgiving", "christmas", "new_year", "july4", "memorial", "labor", "easter"]
FOURIER_K = 3
HOLDOUT_DAYS = 56


def _easter(y: int) -> pd.Timestamp:
    """Anonymous Gregorian algorithm."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    return pd.Timestamp(y, month, (h + l - 7 * m + 114) % 31 + 1)


def _nth_weekday(y, month, weekday, n) -> pd.Timestamp:
    """n-th (1-based; -1 = last) given weekday of a month."""
    days = pd.date_range(pd.Timestamp(y, month, 1), periods=pd.Timestamp(y, month, 1).days_in_month)
    return days[days.weekday == weekday][n if n < 0 else n - 1]


def holiday_dates(year: int) -> dict[str, pd.Timestamp]:
    return {"thanksgiving": _nth_weekday(year, 11, 3, 4), "christmas": pd.Timestamp(year, 12, 25),
            "new_year": pd.Timestamp(year, 1, 1), "july4": pd.Timestamp(year, 7, 4),
            "memorial": _nth_weekday(year, 5, 0, -1), "labor": _nth_weekday(year, 9, 0, 1),
            "easter": _easter(year)}


def _design(dates: pd.DatetimeIndex, t0: pd.Timestamp) -> tuple[np.ndarray, list[str]]:
    """Columns: intercept, 6 DOW dummies (Mon base), per holiday {pre (3 days before), day}, Fourier, trend (yrs)."""
    cols, names = [np.ones(len(dates))], ["const"]
    for d in range(1, 7):
        cols.append((dates.weekday == d).astype(float)); names.append(f"dow_{DOW[d]}")
    pre = {h: np.zeros(len(dates)) for h in HOLIDAYS}
    day = {h: np.zeros(len(dates)) for h in HOLIDAYS}
    for y in range(dates.min().year - 1, dates.max().year + 2):
        for h, hd in holiday_dates(y).items():
            lag = (hd - dates).days.to_numpy()
            pre[h] += (lag >= 1) & (lag <= 3)        # the shopping days before the holiday
            day[h] += lag == 0
    for h in HOLIDAYS:
        cols += [pre[h], day[h]]; names += [f"pre_{h}", f"day_{h}"]
    doy = 2 * np.pi * dates.dayofyear.to_numpy() / 365.25
    for k in range(1, FOURIER_K + 1):
        cols += [np.sin(k * doy), np.cos(k * doy)]; names += [f"sin{k}", f"cos{k}"]
    cols.append((dates - t0).days.to_numpy() / 365.25); names.append("trend")
    return np.column_stack(cols), names


def _daily_total(pos_sales: pd.DataFrame, asof) -> pd.Series:
    s = pos_sales[pos_sales.date <= pd.Timestamp(asof)].groupby("date").sales_usd.sum()
    return s.asfreq("D", fill_value=0.0)                  # closed days (e.g. Christmas) count as zero sales


def _fit(y: pd.Series, t0: pd.Timestamp):
    X, names = _design(y.index, t0)
    beta = np.linalg.lstsq(X, np.log1p(y.to_numpy()), rcond=None)[0]   # min-norm: unseen holidays get ~0
    return beta, names, np.log1p(y.to_numpy()) - X @ beta


def _mape(actual: np.ndarray, pred: np.ndarray) -> float:
    ok = actual > 0
    return float(np.mean(np.abs(pred[ok] - actual[ok]) / actual[ok]))


def backtest(y: pd.Series, holdout_days: int = HOLDOUT_DAYS) -> dict:
    """Fit on all but the last `holdout_days`, score the point forecast vs seasonal-naive (same weekday 52w ago)."""
    train, test = y.iloc[:-holdout_days], y.iloc[-holdout_days:]
    beta, _, _ = _fit(train, y.index[0])
    pred = np.expm1(_design(test.index, y.index[0])[0] @ beta)
    naive = y.shift(364).iloc[-holdout_days:].to_numpy()
    if np.isnan(naive).any():                             # under a year of history: repeat last training week
        naive = np.resize(train.iloc[-7:].to_numpy(), holdout_days)
    return {"mape_model": _mape(test.to_numpy(), pred), "mape_baseline": _mape(test.to_numpy(), naive)}


def settlement_lag(pos_sales: pd.DataFrame) -> tuple[float, np.ndarray]:
    """Card share of the last 8 weeks and the card-weighted pmf of business-day lags (index = lag days)."""
    recent = pos_sales[pos_sales.date > pos_sales.date.max() - pd.Timedelta(days=HOLDOUT_DAYS)]
    card = recent.sales_usd * recent.card_share
    share = float(card.sum() / recent.sales_usd.sum())
    lag = np.busday_count(recent.date.values.astype("datetime64[D]"), recent.settle_date.values.astype("datetime64[D]"))
    pmf = np.bincount(np.clip(lag, 0, None), weights=card.to_numpy())
    return share, pmf / pmf.sum()


def settle(sales: np.ndarray, start: pd.Timestamp, card_share: float, pmf: np.ndarray) -> np.ndarray:
    """Receipts by day for sales[..., i] made on start+i: cash same day, card on the T+k business day w.p. pmf[k].
    Output has extra trailing days so nothing is dropped. shortcut: weekends only, no bank holidays."""
    n = sales.shape[-1]
    days = pd.date_range(start, periods=n).values.astype("datetime64[D]")
    M = np.zeros((n, n + len(pmf) + 3))                   # M[i, j] = share of day-i sales received on day j
    M[np.arange(n), np.arange(n)] = 1 - card_share
    for k, p in enumerate(pmf):
        j = (np.busday_offset(days, k, roll="forward") - days[0]).astype(int)
        M[np.arange(n), j] += p * card_share
    return sales @ M


def implausible_days(pos_scores: pd.DataFrame | None) -> pd.DatetimeIndex:
    """Days to leave out of the sales fit: any store-day with a critical DQ failure, or flagged (dq_score < 0.8) on a
    day the model has no holiday/pre-holiday term for (a real holiday spike is signal, not noise)."""
    if pos_scores is None or pos_scores.empty:
        return pd.DatetimeIndex([])
    from engine.quality.score import DOWNWEIGHT_BELOW
    bad = pos_scores[pos_scores.critical | (pos_scores.dq_score < DOWNWEIGHT_BELOW)]
    if bad.empty:
        return pd.DatetimeIndex([])
    d = pd.DatetimeIndex(pd.to_datetime(bad.id.str.split(":").str[1]).unique()).sort_values()
    X, names = _design(d, d[0])
    hol = X[:, [i for i, n in enumerate(names) if n.startswith(("pre_", "day_"))]].sum(axis=1) > 0
    crit = pd.to_datetime(pos_scores.id[pos_scores.critical].str.split(":").str[1]).unique()
    return d[~hol | d.isin(crit)]


def forecast_pos(pos_sales: pd.DataFrame, asof, horizon_days: int = 91, n_paths: int = 2000, seed: int = 7,
                 exclude_dates=None) -> dict:
    """Daily sales bands, 13-week receipts bands aligned to twcf weeks, backtest MAPE, model components, and
    'paths_weekly' (ndarray [n_paths, 13] receipts; drop before serialising).
    exclude_dates: days left out of the fit (implausible_days); the backtest still scores every day."""
    asof = pd.Timestamp(asof)
    y = _daily_total(pos_sales, asof)
    yf = y.drop(pd.DatetimeIndex(exclude_dates if exclude_dates is not None else []), errors="ignore")
    beta, names, resid = _fit(yf, y.index[0])
    coef = dict(zip(names, beta))

    edges, starts = week_edges(asof, HORIZON_WEEKS)
    n_days = max(horizon_days, int(edges[-1]))
    fdates = pd.date_range(asof + pd.Timedelta(days=1), periods=n_days)
    mu = _design(fdates, y.index[0])[0] @ beta

    rng = np.random.default_rng(seed)
    blocks = resid[len(resid) % 7:].reshape(-1, 7)        # whole weeks, aligned to the most recent day
    nb = -(-n_days // 7)
    draw = blocks[rng.integers(0, len(blocks), (n_paths, nb))].reshape(n_paths, -1)[:, :n_days]
    sales = np.expm1(mu + draw).clip(min=0)               # [n_paths, n_days]

    share, pmf = settlement_lag(pos_sales[pos_sales.date <= asof])
    rec = settle(sales, fdates[0], share, pmf)            # index i = day offset i + 1 from asof
    wk = bucket(np.arange(1, rec.shape[1] + 1), edges)
    paths_weekly = np.zeros((n_paths, HORIZON_WEEKS))
    for w in range(HORIZON_WEEKS):
        paths_weekly[:, w] = rec[:, wk == w].sum(axis=1)

    # card sales made on/before asof that settle after it are known receipts
    hist = pos_sales[(pos_sales.date <= asof) & (pos_sales.settle_date > asof)]
    hw = bucket((hist.settle_date - asof).dt.days.to_numpy(), edges)
    known = np.bincount(hw[hw >= 0], (hist.sales_usd * hist.card_share).to_numpy()[hw >= 0], HORIZON_WEEKS)
    paths_weekly += known

    sp = np.percentile(sales[:, :horizon_days], [5, 50, 95], axis=0)
    wp = np.percentile(paths_weekly, [5, 50, 95], axis=0)
    dow = np.exp(np.r_[0.0, beta[1:7]])
    bt = backtest(y)
    return {
        "daily": [{"date": d.date().isoformat(), "p50": float(m), "p5": float(lo), "p95": float(hi)}
                  for d, lo, m, hi in zip(fdates[:horizon_days], *sp)],
        "weekly": [{"week_start": s.date().isoformat(), "receipts_p50": float(m), "receipts_p5": float(lo),
                    "receipts_p95": float(hi)} for s, lo, m, hi in zip(starts, *wp)],
        "mape_backtest": bt["mape_model"],
        "mape_baseline": bt["mape_baseline"],
        "components": {
            "dow_factors": dict(zip(DOW, (dow / dow.mean()).round(4).tolist())),
            "holiday_lift": {h: round(float(np.expm1(coef[f"pre_{h}"])), 4) for h in HOLIDAYS},
            "trend_pct_yoy": round(float(np.expm1(coef["trend"])), 4),
            "card_share": round(share, 4),
            "card_lag_pmf": pmf.round(4).tolist(),
        },
        "paths_weekly": paths_weekly,
    }


def detect_sales_trends(pos_sales: pd.DataFrame, asof, weeks: int = 8, z_flag: float = -2.0,
                        cusum_k: float = 0.5, cusum_h: float = 4.0) -> list[dict]:
    """Per store: last-`weeks` sales, YoY % vs the same 52-weeks-earlier window, and a slipping flag from a
    z-score of recent weekly log-YoY vs its own history plus a lower CUSUM over the recent weeks."""
    asof = pd.Timestamp(asof)
    df = pos_sales[pos_sales.date <= asof]
    wk = (asof - df.date).dt.days // 7                    # 0 = the 7 days ending at asof
    weekly = df.groupby(["store_id", wk]).sales_usd.sum().unstack(fill_value=0.0)
    names = df.groupby("store_id").store_name.first()
    out = []
    for sid, row in weekly.iterrows():
        recent = row.reindex(range(weeks), fill_value=0.0)
        prior = row.reindex(range(52, 52 + weeks))
        yoy = float(recent.sum() / prior.sum() - 1) if prior.notna().all() and prior.sum() > 0 else None
        # weekly log-YoY series, newest first; history = weeks before the recent window
        lag = row.reindex(range(52, 52 + len(row))).to_numpy()
        cur = row.to_numpy()[: len(lag)]
        ok = (cur > 0) & (lag > 0)
        g = np.where(ok, np.log(np.where(ok, cur, 1) / np.where(ok, lag, 1)), np.nan)
        rec_g, ref_g = g[:weeks], g[weeks:]
        ref_g = ref_g[~np.isnan(ref_g)]
        z = cusum = None
        if len(ref_g) >= 8 and not np.isnan(rec_g).any():
            m, sd = ref_g.mean(), ref_g.std(ddof=1) or 1e-9
            zs = (rec_g[::-1] - m) / sd                   # oldest -> newest
            z = float(zs.mean() * np.sqrt(weeks))
            s, cusum = 0.0, 0.0
            for v in zs:
                s = min(0.0, s + v + cusum_k)
                cusum = min(cusum, s)
        out.append({"store_id": sid, "store_name": names[sid], "sales_8w": float(recent.sum()),
                    "yoy_pct": yoy, "z": z, "cusum_min": cusum,
                    "slipping": bool(z is not None and (z < z_flag or cusum < -cusum_h))})
    return sorted(out, key=lambda r: (r["z"] is None, r["z"] if r["z"] is not None else 0))
