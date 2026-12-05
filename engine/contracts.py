"""Shared contracts. Every module codes against these shapes. Only the lead edits this file.

All money is USD unless a field says otherwise. Dates are ISO 'YYYY-MM-DD' strings in JSON.
"""
from __future__ import annotations

from typing import Any, Literal, TypedDict

import pandas as pd

ASOF = "2026-12-04"          # Friday; last full business day before demo
SEED = 42
GRACE_DAYS = 3               # on-time = paid_date <= due_date + GRACE_DAYS
BAD_DEBT_AGE_DAYS = 120      # open invoices older than this are excluded from forecasts
HORIZON_WEEKS = 13           # week 1 = Mon 2026-12-07 .. Sun 2026-12-13 (cash on Sat/Sun 12/5-6 rolls into week 1)
CURRENCIES = ["USD", "EUR", "GBP", "JPY"]

# ---------------------------------------------------------------- Ledger (engine.data.generator.generate)
# customers: customer_id(str "C001"), name, currency, terms_days(int 30|45|60), credit_limit(float USD),
#            tenure_start(Timestamp), mu_late, sigma_late, dispute_rate, size_mu, size_sigma, story(str|None)
# invoices:  invoice_id(str "INV-000001"), customer_id, currency, amount(float, invoice ccy),
#            amount_usd(float at issue fx), issue_date, due_date, paid_date(NaT = open), disputed(bool),
#            disputed_at_issue(bool, always False -- use this for features), fx_rate_at_issue(float, USD per 1 unit ccy)
# payables:  item_id, category(payroll|rent|saas|ap|tax|debt), currency, amount(float, ccy), amount_usd, due_date
# cash_history: date, balance_usd  (daily operating-account balance for last 24 months, consistent with ledger)


class Ledger(TypedDict):
    customers: pd.DataFrame
    invoices: pd.DataFrame
    payables: pd.DataFrame
    opening_cash: float          # operating-account balance at ASOF (USD)
    cash_history: pd.DataFrame


# ---------------------------------------------------------------- Market (engine.data.market.fetch_all)
class Source(TypedDict):
    key: str
    label: str        # human label for boot screen, e.g. "NY Fed SOFR/EFFR"
    ok: bool          # live fetch succeeded this run
    stale: bool       # True if data_date older than policy.max_data_staleness_bdays business days
    fetched_at: str   # ISO datetime
    data_date: str    # date of the observation


class TBill(TypedDict):
    bdr: float        # bank discount rate, percent (e.g. 3.85)
    cey: float        # coupon-equivalent yield, percent, 365 basis


class MarketData(TypedDict):
    asof: str
    rates: dict[str, float]            # percent, act/360 as published: {"SOFR","EFFR","OBFR"}
    tbills: dict[str, TBill]           # keys "4w","8w","13w","26w","52w" (whatever is available, 4w/8w/13w required)
    fx_spot: dict[str, float]          # USD per 1 unit of ccy: {"EUR":1.05,"GBP":1.27,"JPY":0.0066,"USD":1.0}
    fx_pairs: dict[str, float]         # market-convention quotes for display: {"EURUSD","GBPUSD","USDJPY"}
    fx_hist: pd.DataFrame              # index date, columns EUR/GBP/JPY in USD-per-unit, ~1y daily
    rate_hist: pd.DataFrame            # index date, columns DTB3, DTB4WK, DFF (percent), ~2y
    sources: list[Source]


# ---------------------------------------------------------------- Scores (engine.scoring.ensemble.score_open_book)
# scores DataFrame, one row per OPEN invoice (excluding age > BAD_DEBT_AGE_DAYS):
#   invoice_id, customer_id, customer_name, currency, amount_usd, issue_date, due_date, age_days, days_to_due (neg = overdue),
#   p_lr, p_beta, beta_lo, beta_hi, p_surv, rules_pts, grade (A-E), rules_fired (list[str]),
#   p_ens, disagreement, low_confidence (bool),
#   p_paid_30d (survival-conditional prob of being paid within next 30 days)
# For overdue invoices p_* = P(paid within 30d) conditional (on-time is already impossible); flag column is_overdue.


class TTP:  # time-to-pay model protocol (engine.scoring.survival)
    def sf(self, t, customer_ids):  # -> ndarray [n, len(t)]: S(t) for each invoice's customer, t in days since issue
        raise NotImplementedError

    def params(self, customer_ids):  # -> (lam: ndarray[n], rho: ndarray[n])  Weibull scale/shape per row
        raise NotImplementedError


ProposalStatus = Literal["BLOCKED", "RECOMMEND_ONLY", "PENDING_APPROVAL", "AUTO_EXECUTED_SIM",
                         "EXECUTED_SIM", "REJECTED"]
AlertTier = Literal["FLASH", "PRIORITY", "ROUTINE"]


class Snapshot(TypedDict):
    """out/snapshot.json -- the ONLY thing the UI and the agent read. JSON-serialisable (no DataFrames)."""
    asof: str
    generated_at: str
    version: str
    kpis: dict[str, float]
    # keys: operating_cash, buffer, idle_cash (= operating_cash - buffer), investable (ladder total),
    #       blended_yield (pct), cash_at_risk (P5 of min balance), dso, bpdso, add, coverage_weeks
    #       (operating_cash / avg weekly gross disbursements), low_conf_ar_share (0..1), fx_var95
    market: dict[str, Any]
    # {asof, rates{SOFR,EFFR,OBFR}, tbills{4w:{bdr,cey},...}, fx_pairs{EURUSD,GBPUSD,USDJPY},
    #  spark{SOFR:[...30], DTB3:[...60], EURUSD:[...60]}, trends{DTB3:{slope_bp_per_month, dir:"up|down|flat"}, EURUSD:{...}}}
    sources: list[Source]
    forecast: dict[str, Any]
    # {weeks:[{week, week_start, receipts, disbursements, net, end_det, p5, p50, p95}], cash_at_risk, min_week,
    #  buffer, opening_cash, actuals:[{week_start, end_balance}] (last 4 weeks)}
    variance: dict[str, Any]
    # {weeks:[{week_start, forecast, actual, variance, pct}], by_category:[{category, forecast, actual, variance}],
    #  wape, bias, waterfall:[{label, value}]}
    scores: list[dict[str, Any]]          # rows of the scores DataFrame (dates as str), sorted by amount_usd desc;
    #  p_paid_30d is min(Weibull, empirical aging curve) when overdue; doubtful = > 60 days past due
    model_metrics: dict[str, Any]         # {lr:{auc,brier}, beta:{...}, surv:{...}, rules:{...}, ens:{...}, weights:{lr,beta,surv,rules}, n_holdout,
    #  aging_p30:{"0-30","31-60","61-90","91-120": P(paid next 30d | unpaid at that dpd)}}
    trends: dict[str, Any]
    # {customers:[{customer_id, name, status:"alarm|watch|ok|improving", alarm_idx, slope, cusum:[...], days_late:[...],
    #              ontime_roll:[...], lead_invoices (int|None: invoices between CUSUM alarm and on-time rate < 50%)}],
    #  dso:[{week_start, dso, bpdso, add, z}], zflags:[...]}
    ladder: dict[str, Any]
    # {legs:[{tenor:"13w", weeks:13, amount (cash invested), face, bdr, cey, price, maturity}],
    #  total, buffer, pickup_usd, deposit_rate, p_breach (fraction of MC paths dipping below buffer with ladder locked)}
    fx: dict[str, Any]
    # {exposure:[{ccy, ar_usd, ap_usd (AP due within match_days), net_usd, vol_ann, ap_13w_usd, net_13w_usd}],
    #  var95, var99 (on net_usd), horizon_days:10 (VaR holding period), match_days:60}
    collections: list[dict[str, Any]]     # [{invoice_id, customer_name, amount_usd, p_ens, p_paid_30d, p_late, days_overdue,
    #  exp_days_late, carry_cost, action:"draft_dunning_email|escalate_credit_hold"}]
    alerts: list[dict[str, Any]]          # [{tier, code, title, detail, evidence}]
    delta: list[dict[str, Any]]           # [{kind, subject, from, to, tag:"ESCALATED|IMPROVED", severity}];
    #  kind "customer" cards: from/to are "39%" strings (from may be None), plus exposure_usd, detail
    policy: dict[str, Any]                # copy of policy.json


class Proposal(TypedDict):
    id: str
    kind: Literal["tbill_ladder", "collection", "mmf_sweep"]
    params: dict[str, Any]       # tbill_ladder: {legs:[{tenor, amount}], total}; collection: {invoice_ids, email}
    rationale: str
    evidence_refs: list[str]
    policy: dict[str, Any]       # {passed: bool, checks:[{name, ok, detail}]}
    status: ProposalStatus
    approvals_required: int
    approvals: list[dict[str, str]]   # [{approver, ts}]
    created_by: str              # "agent" | "user"
    run_id: str
    created_at: str
