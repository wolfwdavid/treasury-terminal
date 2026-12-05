"""Synthetic, seeded AR/AP ledger (SPEC 3b). Deterministic for a given seed; runs in well under a second.

History uses fixed FX rates (USD per 1 unit), passed in via `fx` or FX_HIST below, so amount_usd is stable.
The payables table spans history AND the next 16 weeks: rows with due_date <= asof are already paid,
rows after asof are the scheduled outflows the forecast consumes.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import ASOF, SEED, Ledger

FX_HIST = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "JPY": 0.0067}
CCY_SHARE = {"USD": 0.70, "EUR": 0.15, "GBP": 0.10, "JPY": 0.05}
TARGET_INVOICES = 3500       # includes a 90-day warm-up before the window so AR starts at steady state
WARMUP_DAYS = 90
IDLE_TARGET_USD = 8_000_000      # opening_cash = 2-week buffer + this (story: "invest all idle cash" gets blocked)
BUFFER_WEEKS = 2
SURPLUS_WEEKLY = 50_000      # steady-state operating surplus so history drifts gently upward

NAMES = [
    "Halcyon Retail", "Northwind Logistics", "Kaito Trading KK", "Bramblecote Foods", "Larkspur Medical",
    "Ironvale Fabrication", "Quillon Media", "Saltmarsh Outfitters", "Tessaract Labs", "Ambergate Hotels",
    "Copperline Freight", "Fennwick Pharma", "Gildhall Publishing", "Harrowgate Energy", "Juniper Ridge Farms",
    "Kestrel Aviation Parts", "Lumenfield Optics", "Marlow & Pike Legal", "Nettlebrook Textiles", "Oakhurst Builders",
    "Pellucid Software", "Ravensholm Brewing", "Silverbirch Clinics", "Thornbury Motors", "Umberleigh Paper",
    "Vantor Robotics", "Westerly Marine", "Yarrowfield Dairy", "Zephyr Climate Systems", "Ashcombe Instruments",
    "Bellwether Insurance Svcs", "Corriveau Distribution", "Dunmore Glassworks", "Elderwood Furniture",
    "Foxley Semiconductors", "Glenhaven Senior Living", "Hollins Agritech", "Isola Cosmetics",
    "Brightwater Analytics", "Mossgiel Tools",
]
HALCYON, NORTHWIND, KAITO = 0, 1, 2


def month_index(dates: pd.Series, asof: str = ASOF, months: int = 24) -> pd.Series:
    """1-based month of the history window (1 = oldest, `months` = latest)."""
    start = pd.Timestamp(asof) - pd.DateOffset(months=months)
    return ((dates - start).dt.days // 30.4375 + 1).clip(1, months).astype(int)


def generate(seed: int = SEED, asof: str = ASOF, n_customers: int = 40, months: int = 24,
             fx: dict[str, float] | None = None) -> Ledger:
    fx = fx or FX_HIST
    rng = np.random.default_rng(seed)
    asof_ts = pd.Timestamp(asof)
    start = asof_ts - pd.DateOffset(months=months)
    n = n_customers
    thin = [n - 2, n - 1]
    special = [HALCYON, NORTHWIND, KAITO]

    # ------------------------------------------------------------ customers
    names = [NAMES[i] if i < len(NAMES) else f"Account {i + 1:03d}" for i in range(n)]
    ccy = np.array(["USD"] * n, dtype=object)
    free = rng.permutation([i for i in range(n) if i not in special + thin])
    k_eur, k_gbp, k_jpy = round(n * 0.15), round(n * 0.10), round(n * 0.05) - 1  # Kaito is the other JPY
    ccy[free[:k_eur]] = "EUR"
    ccy[free[k_eur:k_eur + k_gbp]] = "GBP"
    ccy[free[k_eur + k_gbp:k_eur + k_gbp + k_jpy]] = "JPY"
    ccy[KAITO] = "JPY"

    mu_late = rng.gamma(2.0, 3.0, n) - 2.0
    sigma_late = rng.uniform(1.5, 5.0, n)
    dispute_rate = rng.beta(1, 30, n)
    size_mu = rng.normal(np.log(40_000), 0.8, n)
    size_sigma = rng.uniform(0.25, 0.6, n)
    terms = rng.choice([30, 45, 60], n, p=[0.5, 0.3, 0.2])
    tenure_start = asof_ts - pd.to_timedelta(np.round(rng.uniform(0.5, 8.0, n) * 365), unit="D")
    lam = rng.gamma(2.0, 0.5, n)  # invoices per week

    # planted stories
    mu_late[HALCYON], sigma_late[HALCYON], size_mu[HALCYON], terms[HALCYON] = -3.0, 1.5, np.log(60_000), 30
    mu_late[NORTHWIND], sigma_late[NORTHWIND], size_mu[NORTHWIND], terms[NORTHWIND] = 8.0, 3.0, np.log(180_000), 45
    sigma_late[KAITO] = 3 * np.median(np.delete(sigma_late, special))
    mu_late[KAITO] = 4.0
    tenure_start = pd.DatetimeIndex(tenure_start).to_numpy()
    tenure_start[[HALCYON, NORTHWIND, KAITO]] = (asof_ts - pd.to_timedelta([5 * 365, 6 * 365, 4 * 365], unit="D")).to_numpy()
    tenure_start[thin] = (asof_ts - pd.to_timedelta([55, 70], unit="D")).to_numpy()
    lam[[HALCYON, NORTHWIND, KAITO]] = [1.0, 1.5, 0.8]

    # scale non-special billing rates so each currency hits its share of TARGET_INVOICES
    bill_start = np.maximum(tenure_start, (start - pd.Timedelta(days=WARMUP_DAYS)).to_datetime64())
    weeks = (asof_ts.to_datetime64() - bill_start) / np.timedelta64(7, "D")
    for c, share in CCY_SHARE.items():
        grp = (ccy == c) & ~np.isin(np.arange(n), thin)
        fixed = grp & np.isin(np.arange(n), special)
        scal = grp & ~fixed
        target = share * TARGET_INVOICES - (5 if c == "USD" else 0)  # thin customers bill 2 + 3 USD invoices
        lam[scal] *= (target - (lam * weeks)[fixed].sum()) / (lam * weeks)[scal].sum()

    customers = pd.DataFrame({
        "customer_id": [f"C{i + 1:03d}" for i in range(n)], "name": names, "currency": ccy,
        "terms_days": terms.astype(int), "credit_limit": 0.0, "tenure_start": pd.to_datetime(tenure_start),
        "mu_late": mu_late, "sigma_late": sigma_late, "dispute_rate": dispute_rate,
        "size_mu": size_mu, "size_sigma": size_sigma, "story": None,
    })
    customers.loc[HALCYON, "story"] = "drift_late"
    customers.loc[NORTHWIND, "story"] = "improving"
    customers.loc[KAITO, "story"] = "high_variance_jpy"
    customers.loc[thin, "story"] = "thin_history"

    # ------------------------------------------------------------ invoices
    macro = rng.normal(0.0, 1.0, months + 1)
    rows = []
    for i in range(n):
        if i in thin:
            cnt = 2 if i == thin[0] else 3
            issue = pd.DatetimeIndex(bill_start[i] + pd.to_timedelta(np.sort(rng.choice(np.arange(5, 50), cnt, replace=False)), unit="D"))
        else:
            wk = pd.date_range(pd.Timestamp(bill_start[i]).normalize() - pd.Timedelta(days=pd.Timestamp(bill_start[i]).weekday()),
                               asof_ts, freq="W-MON")
            counts = rng.poisson(lam[i], len(wk))
            issue = pd.DatetimeIndex(np.repeat(wk.values, counts)) + pd.to_timedelta(rng.integers(0, 5, counts.sum()), unit="D")
            issue = issue[(issue >= bill_start[i]) & (issue <= asof_ts)]
        m = len(issue)
        usd = np.exp(rng.normal(size_mu[i], size_sigma[i], m))
        amount = np.round(usd / fx[ccy[i]], 0 if ccy[i] == "JPY" else 2)
        due = issue + pd.to_timedelta(int(terms[i]), unit="D")
        mon = month_index(pd.Series(issue), asof, months).to_numpy()
        qend = ((pd.Series(due) + pd.offsets.QuarterEnd(0)) - pd.Series(due)).dt.days.lt(5)  # last 5 days of quarter
        disputed = rng.random(m) < dispute_rate[i]
        late = np.maximum(-5, mu_late[i] + sigma_late[i] * rng.standard_normal(m) + 3 * qend.to_numpy() + macro[mon])
        late += 15 * disputed
        if i == HALCYON:
            late += 0.6 * np.cumsum(mon >= 16) * (mon >= 16)  # gentle ramp from month 16: CUSUM leads the on-time collapse by 7+ invoices
        if i == NORTHWIND:
            late = np.maximum(-5, late - np.minimum(10, 0.5 * np.cumsum(mon >= 15) * (mon >= 15)))
        paid = due + pd.to_timedelta(np.round(late), unit="D")
        never = rng.random(m) < 0.005  # rare write-offs -> stay open, age out past BAD_DEBT_AGE_DAYS
        paid = paid.where(~never & (paid <= asof_ts))
        rows.append(pd.DataFrame({
            "customer_id": customers.customer_id[i], "currency": ccy[i], "amount": amount,
            "amount_usd": amount * fx[ccy[i]], "issue_date": issue, "due_date": due, "paid_date": paid,
            "disputed": disputed, "disputed_at_issue": False, "fx_rate_at_issue": fx[ccy[i]],
        }))
    invoices = pd.concat(rows).sort_values(["issue_date", "customer_id"], kind="stable").reset_index(drop=True)
    invoices.insert(0, "invoice_id", [f"INV-{k + 1:06d}" for k in range(len(invoices))])
    monthly = invoices.groupby("customer_id").amount_usd.sum() / months
    customers["credit_limit"] = (customers.customer_id.map(monthly).fillna(50_000) * 2.5).round(-4).clip(lower=50_000)

    # ------------------------------------------------------------ payables
    end = asof_ts + pd.Timedelta(weeks=16)
    items = []

    def add(cat, dates, amounts, cur="USD"):
        dates = pd.DatetimeIndex(dates)
        items.append(pd.DataFrame({"category": cat, "currency": cur, "amount": np.broadcast_to(amounts, len(dates)).astype(float),
                                   "due_date": dates}))

    add("payroll", pd.date_range(start, end, freq="2W-FRI"), 1_100_000)
    add("payroll", [t for y in range(start.year, end.year + 1) if start <= (t := pd.Timestamp(f"{y}-01-29")) <= end],
        600_000)                                                            # annual bonus run; week 8
    add("rent", pd.date_range(start, end, freq="MS"), 180_000)
    for d, amt in zip(rng.integers(1, 28, 6), np.round(rng.uniform(8_000, 45_000, 6), -2)):
        add("saas", pd.date_range(start, end, freq="MS") + pd.Timedelta(days=int(d) - 1), amt)
    tax = [t for y in range(start.year, end.year + 1) for t in pd.to_datetime([f"{y}-01-15", f"{y}-04-15", f"{y}-06-15", f"{y}-09-15"])]
    add("tax", [t for t in tax if start <= t <= end], 1_800_000)          # quarterly estimated tax; Jan 15 lands in week 6
    add("debt", pd.date_range(start, end, freq="MS") + pd.Timedelta(days=19), 160_000)
    add("debt", [t for y in range(start.year, end.year + 1) if start <= (t := pd.Timestamp(f"{y}-01-20")) <= end],
        2_000_000)                                                          # annual term-loan principal; week 7
    # AP tracks collections (billing lagged ~6 weeks) so the history stays balanced as the book grows
    fixed_weekly = sum(float(d.amount.sum()) for d in items) / ((end - start).days / 7)
    wk = pd.date_range(start, end, freq="W-MON")
    monday = invoices.issue_date - pd.to_timedelta(invoices.issue_date.dt.weekday, unit="D")
    billing = invoices.groupby(monday).amount_usd.sum()
    billing = billing.reindex(pd.date_range(billing.index.min(), wk[-1], freq="W-MON"), fill_value=0.0)
    billing[billing.index > asof_ts - pd.Timedelta(days=7)] = np.nan   # current week is partial
    ap_target = (billing.rolling(8, min_periods=4).mean().shift(6).ffill() - fixed_weekly - SURPLUS_WEEKLY).reindex(wk)
    counts = rng.poisson(10, len(wk))
    ap_dates = pd.DatetimeIndex(np.repeat(wk.values, counts)) + pd.to_timedelta(rng.integers(0, 5, counts.sum()), unit="D")
    ap_mean = np.repeat(ap_target.clip(lower=100_000).to_numpy() / 10, counts)
    ap_usd = ap_mean * np.exp(rng.normal(-0.9 ** 2 / 2, 0.9, len(ap_dates)))
    ap_ccy = np.where(rng.random(len(ap_dates)) < 0.2, "EUR", "USD")
    ap_fx = np.where(ap_ccy == "EUR", fx["EUR"], 1.0)
    items.append(pd.DataFrame({"category": "ap", "currency": ap_ccy, "amount": np.round(ap_usd / ap_fx, 2), "due_date": ap_dates}))
    payables = pd.concat(items).sort_values(["due_date", "category"], kind="stable").reset_index(drop=True)
    payables = payables[(payables.due_date >= start) & (payables.due_date <= end)].reset_index(drop=True)
    payables["amount_usd"] = payables.amount * payables.currency.map(fx)
    payables.insert(0, "item_id", [f"P-{k + 1:06d}" for k in range(len(payables))])

    # ------------------------------------------------------------ opening cash + history
    fwd = payables[(payables.due_date > asof_ts) & (payables.due_date < asof_ts + pd.Timedelta(days=3 + 7 * 13))]
    buffer = BUFFER_WEEKS * fwd.amount_usd.sum() / 13
    opening_cash = round(buffer + IDLE_TARGET_USD, -3)

    days = pd.date_range(start.normalize(), asof_ts, freq="D")
    inflow = invoices.dropna(subset=["paid_date"]).groupby("paid_date").amount_usd.sum().reindex(days, fill_value=0.0)
    outflow = payables[payables.due_date <= asof_ts].groupby("due_date").amount_usd.sum().reindex(days, fill_value=0.0)
    net = inflow - outflow
    after = net[::-1].cumsum()[::-1].shift(-1, fill_value=0.0)  # net flow strictly after each day
    cash_history = pd.DataFrame({"date": days, "balance_usd": (opening_cash - after).to_numpy()})

    return Ledger(customers=customers, invoices=invoices, payables=payables,
                  opening_cash=float(opening_cash), cash_history=cash_history)
