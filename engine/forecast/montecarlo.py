"""13-week Monte Carlo cash forecast (SPEC 4d). Entry point: forecast_13w."""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.ap.schedule import build_ap_schedule, projected_purchases
from engine.contracts import ASOF, HORIZON_WEEKS
from engine.data.generator import PO_PRICES
from engine.forecast.sales import forecast_pos, implausible_days
from engine.forecast.twcf import billing_kernel, bucket, deterministic, load_policy

MC_SEED = 7


def calibrate_shock(invoices: pd.DataFrame, asof, settle_days: int = 120) -> float:
    """Sd of the common monthly factor in log days-to-pay (customer mix removed): the shared shock on lambda.

    Uses issue months old enough to be fully settled, so late payers are not censored out of recent months.
    """
    asof = pd.Timestamp(asof)
    p = invoices.dropna(subset=["paid_date"])
    p = p[(p.issue_date <= asof - pd.Timedelta(days=settle_days)) & (p.issue_date > asof - pd.DateOffset(months=24))]
    logd = np.log((p.paid_date - p.issue_date).dt.days.clip(lower=1).astype(float))
    resid = logd - logd.groupby(p.customer_id).transform("mean")
    return float(resid.groupby(p.issue_date.dt.to_period("M")).mean().std())


def _fx_factors(market, ccys, edges, n_paths, rng) -> dict[str, np.ndarray]:
    """Zero-drift GBM multipliers [n_paths, weeks] per foreign currency, correlated via daily log-return cov."""
    hist = market["fx_hist"]
    cols = [c for c in ccys if c in hist.columns]
    if not cols:
        return {}
    rets = np.log(hist[cols].dropna()).diff().dropna()
    chol = np.linalg.cholesky(rets.cov().to_numpy() + 1e-14 * np.eye(len(cols)))
    dt = np.diff(edges) * 5 / 7                                         # business days per week bucket
    shocks = rng.standard_normal((n_paths, len(dt), len(cols))) @ chol.T * np.sqrt(dt)[None, :, None]
    logf = np.cumsum(shocks, axis=1)
    return {c: np.exp(logf[:, :, k]) for k, c in enumerate(cols)}


def _billing_draws(rate: float, sd: float, size, rng) -> np.ndarray:
    """Non-negative weekly billing with mean `rate` and sd `sd` (gamma: clipping a normal at 0 biases the mean up)."""
    if rate <= 0 or sd <= 0:
        return np.full(size, max(rate, 0.0))
    return rng.gamma((rate / sd) ** 2, sd ** 2 / rate, size)


def simulate(det: dict, market, opening_cash: float, shock_sd: float, n_paths: int = 5000,
             seed: int = MC_SEED) -> np.ndarray:
    """End-of-week balance paths [n_paths, weeks] consistent with `deterministic` at zero shock."""
    rng = np.random.default_rng(seed)
    edges = det["edges"]
    W = len(edges) - 1
    z = rng.standard_normal(n_paths)
    shock = np.exp(shock_sd * z)                                        # [n]
    # billing kernels are costly per path: evaluate on a 0.05-sd grid of z (<1% error in lambda) and gather
    zg, zi = np.unique(np.round(z / 0.05) * 0.05, return_inverse=True)

    rec = {}                                                            # ccy -> [n, W] USD receipts
    # open AR: conditional pay time given unpaid at age a, drawn with the SAME shocked scale used for S(a)
    ar = det["ar"]
    if len(ar):
        lam = ar.lam.to_numpy()[None, :] * shock[:, None]
        rho, a = ar.rho.to_numpy()[None, :], ar.age.to_numpy()[None, :]
        u = rng.random(lam.shape)
        t = lam * ((a / lam) ** rho - np.log(u)) ** (1 / rho)
        h = ar.haz.to_numpy()[None, :] / shock[:, None]                 # doubtful: exponential, same common shock
        t = np.where(np.isnan(h), t, a - np.log(u) / h)
        wk = bucket(t - a, edges)
        for c in ar.currency.unique():
            m = (ar.currency == c).to_numpy()
            w = wk[:, m]
            usd = np.broadcast_to(ar.usd.to_numpy()[m], w.shape)
            ok = w >= 0
            idx = (np.arange(n_paths)[:, None] * W + w)[ok]
            rec[c] = rec.get(c, 0) + np.bincount(idx, usd[ok], n_paths * W).reshape(n_paths, W)

    # new billing: per customer-week draw (mean rate, sd from the last 12 weeks), collected along the shocked portfolio kernel
    rr = det["rr"]
    for i, row in enumerate(rr.itertuples()):
        bill = _billing_draws(row.rate, row.sd, (n_paths, W), rng)
        K = billing_kernel(det["bill_lam"][i] * np.exp(shock_sd * zg), det["bill_rho"][i], edges,
                           det["issue_ends"])[zi]                       # [n, j, w]
        rec[row.currency] = rec.get(row.currency, 0) + np.einsum("nj,njw->nw", bill, K)

    fxf = _fx_factors(market, [c for c in rec if c != "USD"], edges, n_paths, rng)
    receipts = sum(r * fxf.get(c, 1.0) for c, r in rec.items()) if rec else np.zeros((n_paths, W))
    return opening_cash + np.cumsum(receipts - det["disb"][None, :], axis=1)


def _actuals(cash_history: pd.DataFrame, first_monday: pd.Timestamp, n: int = 4) -> list[dict]:
    """End balance of each of the last n Mon-Sun weeks before week 1 (last one may end before Sunday)."""
    h = cash_history.set_index("date").balance_usd
    out = []
    for k in range(n, 0, -1):
        start = first_monday - pd.Timedelta(weeks=k)
        upto = h[h.index < start + pd.Timedelta(days=7)]
        if len(upto):
            out.append({"week_start": start.date().isoformat(), "end_balance": float(upto.iloc[-1])})
    return out


def _dq_critical(ledger, dataset: str) -> dict[str, list[str]]:
    """{record id: critical check ids} for records with a critical data-quality failure (ledger['dq'] from the pipeline).
    Uniqueness checks flag both copies of a duplicate; find_duplicates already holds the later copy and keeps the
    original payable, so they are left to the 3-way match."""
    rs = (ledger.get("dq") or {}).get(dataset)
    if rs is None:
        return {}
    from engine.quality import CHECKS
    crit = {c.id for c in CHECKS if c.severity == "critical" and c.dimension != "uniqueness"}
    out = {i: [f for f in fl if f in crit] for i, fl in zip(rs.id[rs.critical], rs.failed_check_ids[rs.critical])}
    return {i: fl for i, fl in out.items() if fl}


def vendor_ap(ledger, asof, market, policy: dict, edges: np.ndarray) -> dict:
    """Vendor cash-out per forecast week: open invoices on their Tue/Thu run (HOLD excluded, discounts taken where
    TAKE) plus run-rate purchases not yet invoiced. Also the held amount per week and the open schedule itself."""
    asof = pd.Timestamp(asof)
    sched = build_ap_schedule(ledger["vendors"], ledger["vendor_invoices"], asof, policy["deposit_rate"],
                              market["tbills"]["13w"]["cey"], po_prices=PO_PRICES, dq_hold=_dq_critical(ledger, "vendor_invoices"))
    proj = projected_purchases(ledger["vendors"], ledger["vendor_invoices"], asof, int(edges[-1]),
                               sched.attrs["hurdle_pct"])
    W = len(edges) - 1

    def weekly(dates, usd) -> np.ndarray:
        w = bucket((pd.to_datetime(dates) - asof).dt.days.to_numpy(float), edges)
        return np.bincount(w[w >= 0], np.asarray(usd, float)[w >= 0], W)

    held = sched[sched.hold]
    return {"schedule": sched, "open": weekly(sched.pay_date, sched.cash_usd),
            "projected": weekly(proj.pay_date, proj.cash_usd), "held": weekly(held.pay_date, held.amount_usd)}


def forecast_13w(ledger, scores, ttp, market, asof=ASOF, n_paths: int = 5000, policy: dict | None = None,
                 seed: int = MC_SEED, shock_sd: float | None = None) -> dict:
    """Contract `forecast` dict plus 'paths' (ndarray [n_paths, 13] end balances; drop before serialising).

    shock_sd: common log-shock on every customer's Weibull scale (customers pay late together);
    default is calibrated from history by calibrate_shock.
    """
    policy = load_policy(policy)
    ids = scores.invoice_id if scores is not None else None
    haz = None
    if scores is not None and "doubtful" in scores:
        # doubtful (>60 dpd) and anything past the first 30-dpd aging bucket, where history says recovery is rare:
        # constant hazard from its empirical 30d recovery instead of the Weibull's ~100% in week 1
        d = scores[scores.doubtful | (scores.days_to_due < -30)]
        haz = dict(zip(d.invoice_id, -np.log1p(-d.p_paid_30d.clip(upper=1 - 1e-9)) / 30))
    det = deterministic(ledger, ttp, asof, market["fx_spot"], ids=ids, weeks=HORIZON_WEEKS, hazard=haz)
    W = HORIZON_WEEKS
    ap = vendor_ap(ledger, asof, market, policy, det["edges"]) if "vendor_invoices" in ledger else None
    pos = forecast_pos(ledger["pos_sales"], asof, n_paths=n_paths, seed=seed,
                       exclude_dates=implausible_days((ledger.get("dq") or {}).get("pos_sales")))         if "pos_sales" in ledger else None
    rec_ar, disb_other = det["receipts"], det["disb"]
    rec_pos = pos["paths_weekly"].mean(axis=0) if pos else np.zeros(W)
    disb_vendor = ap["open"] + ap["projected"] if ap else np.zeros(W)
    det = {**det, "receipts": rec_ar + rec_pos, "disb": disb_other + disb_vendor}
    opening = float(ledger["opening_cash"])
    end_det = opening + np.cumsum(det["receipts"] - det["disb"])
    shock_sd = calibrate_shock(ledger["invoices"], asof) if shock_sd is None else shock_sd
    paths = simulate(det, market, opening, shock_sd, n_paths, seed)
    if pos:  # simulate() draws wholesale AR only; retail receipt paths are independent of its payment shock
        paths = paths + np.cumsum(pos["paths_weekly"], axis=1)
    p5, p50, p95 = np.percentile(paths, [5, 50, 95], axis=0)
    buffer = policy["min_buffer_weeks"] * float(det["disb"].mean())    # avg weekly gross disbursements

    weeks = [{"week": w + 1, "week_start": det["starts"][w].date().isoformat(),
              "receipts": float(det["receipts"][w]), "disbursements": float(det["disb"][w]),
              "net": float(det["receipts"][w] - det["disb"][w]), "end_det": float(end_det[w]),
              "receipts_ar": float(rec_ar[w]), "receipts_pos": float(rec_pos[w]),
              "disb_vendor": float(disb_vendor[w]), "disb_vendor_open": float(ap["open"][w]) if ap else 0.0,
              "disb_other": float(disb_other[w]), "held_usd": float(ap["held"][w]) if ap else 0.0,
              "p5": float(p5[w]), "p50": float(p50[w]), "p95": float(p95[w])} for w in range(HORIZON_WEEKS)]
    gross = np.cumsum(det["receipts"] + det["disb"])
    return {
        "weeks": weeks,
        "cash_at_risk": float(np.percentile(paths.min(axis=1), 5)),
        "min_week": int(np.argmin(p5)) + 1,
        "buffer": buffer,
        "opening_cash": opening,
        "actuals": _actuals(ledger["cash_history"], det["starts"][0]),
        "n_paths": n_paths,
        "shock_sd": shock_sd,
        "mc_p50_gap": float(np.max(np.abs(p50 - end_det) / gross)),     # vs deterministic, per gross flows to date
        "paths": paths,          # ndarray; pop before serialising
        "ap_schedule": ap["schedule"] if ap else None,   # DataFrame; pop before serialising
        "pos": pos,              # forecast_pos dict incl. paths_weekly; pop before serialising
    }
