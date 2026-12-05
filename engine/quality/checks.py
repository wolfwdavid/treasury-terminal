"""Declarative data-quality checklist.

Each Check returns a boolean Series indexed by record id (True = record passes), or None when the check
cannot run (missing reference data / column) -> status 'n/a'. Record ids per dataset are given by record_ids().
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
import pandas as pd

from engine.contracts import ASOF, CURRENCIES

DIMENSIONS = ["completeness", "validity", "accuracy", "consistency",
              "timeliness", "uniqueness", "integrity", "plausibility"]
SEVERITY_WEIGHT = {"critical": 0.6, "major": 0.25, "minor": 0.1}
THRESHOLD = {"critical": 1.0, "major": 0.99, "minor": 0.95}

AR_MODELS = ["lr", "beta", "surv", "rules", "ens", "cash_forecast", "trends"]
AP_MODELS = ["ap_schedule", "payment_run", "run_rate", "cash_forecast"]
POS_MODELS = ["sales_model", "cash_forecast"]
MKT_MODELS = ["tbill_ladder", "fx_var", "discount_hurdle", "ap_price_check"]

# Price band vs USDA cutout ($/lb). Assumption: wholesale prices per lb for boxed sub-primals / retail-ready cuts sit
# between ~1x (trim, grind) and ~3.5x (ribeye, strip) the composite cutout for beef; pork retail/processed items
# (sausage, chops, bacon) carry wider markups, 1.5-8x the pork carcass cutout (belly is ~7x at a $68/cwt cutout).
# Only BF-/PK- SKUs are checked.
PRICE_BANDS = {"BF": ("usda_beef_choice_cwt", 1.0, 3.5), "PK": ("usda_pork_cutout_cwt", 1.5, 8.0)}
PRICE_TOL = 0.02         # billed unit price more than 2% over/under the PO contract price is a PRICE_VARIANCE
CATCH_WEIGHT_TOL = 0.03   # +-3% received vs PO weight is normal catch-weight variance
ENTRY_LAG_DAYS = 5
BANK_CHANGE_HOLD_DAYS = 30

Fn = Callable[[dict, dict], "pd.Series | None"]


@dataclass(frozen=True)
class Check:
    id: str
    dataset: str
    dimension: str
    severity: str
    rule: str
    fix_hint: str
    used_by: tuple[str, ...]
    fn: Fn
    pack: str = "core"   # 'core' = any company; otherwise an optional industry pack enabled in policy.json

    @property
    def threshold(self) -> float:
        return THRESHOLD[self.severity]

    @property
    def frameworks(self) -> list[dict]:
        return frameworks(self)


# ---------------------------------------------------------------- framework tags
# DAMA-DMBOK2 and ISO/IEC 25012 name the dimension the check measures. uniqueness has no ISO 25012 characteristic,
# so it gets none. BCBS 239 only for checks feeding cash / liquidity / market-risk numbers; SOX / IPE only for data
# used in a financial control (AP, payments, payables, cash); SR 11-7 only when a statistical model consumes the data.
DAMA = {"completeness": "Completeness", "validity": "Validity", "accuracy": "Accuracy", "consistency": "Consistency",
        "timeliness": "Timeliness", "uniqueness": "Uniqueness", "integrity": "Integrity", "plausibility": "Reasonability"}
ISO25012 = {"completeness": "Completeness", "validity": "Accuracy (syntactic)", "accuracy": "Accuracy (semantic)",
            "consistency": "Consistency", "timeliness": "Currentness", "integrity": "Consistency (referential integrity)",
            "plausibility": "Credibility"}
RISK_USES = {"cash_forecast", "variance", "tbill_ladder", "fx_var"}
BCBS239 = {"completeness": "Principle 4 Completeness", "timeliness": "Principle 5 Timeliness"}
CONTROL_DATASETS = {"vendor_invoices", "vendors", "payables", "cash_history"}
SOX_DIMS = {"completeness", "validity", "accuracy", "consistency", "uniqueness", "integrity"}
MODELS = {"lr", "beta", "surv", "rules", "ens", "cash_forecast", "sales_model", "fx_var"}


def frameworks(c: "Check") -> list[dict]:
    out = [{"name": "DAMA-DMBOK", "ref": DAMA[c.dimension]}]
    if c.dimension in ISO25012:
        out.append({"name": "ISO/IEC 25012", "ref": ISO25012[c.dimension]})
    if RISK_USES & set(c.used_by) and c.dimension != "plausibility":
        out.append({"name": "BCBS 239", "ref": BCBS239.get(c.dimension, "Principle 3 Accuracy & Integrity")})
    if c.dataset in CONTROL_DATASETS and c.dimension in SOX_DIMS:
        out.append({"name": "SOX / IPE", "ref": "completeness & accuracy of data used in a financial control"})
    if MODELS & set(c.used_by):
        out.append({"name": "SR 11-7", "ref": "data quality of model inputs"})
    return out


# ---------------------------------------------------------------- record ids
def record_ids(dataset: str, df: pd.DataFrame) -> pd.Index:
    """Stable string id per row; the key gate() joins record scores on."""
    if dataset == "invoices":
        return pd.Index(df["invoice_id"].astype(str))
    if dataset == "customers":
        return pd.Index(df["customer_id"].astype(str))
    if dataset == "vendors":
        return pd.Index(df["vendor_id"].astype(str))
    if dataset == "vendor_invoices":  # same invoice_no can arrive via ERP and PAPER
        return pd.Index(df["invoice_no"].astype(str) + "/" + df["source"].astype(str))
    if dataset == "payables":
        return pd.Index(df["item_id"].astype(str))
    if dataset == "pos_sales":
        return pd.Index(df["store_id"].astype(str) + ":" + pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d"))
    if dataset == "cash_history":
        return pd.Index(pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d"))
    raise KeyError(dataset)


def _s(dataset: str, df: pd.DataFrame, values) -> pd.Series:
    return pd.Series(np.asarray(values, dtype=bool), index=record_ids(dataset, df))


def _df(ledger: dict, name: str) -> pd.DataFrame | None:
    df = ledger.get(name)
    return df if isinstance(df, pd.DataFrame) else None


def _req(dataset: str, cols: list[str]) -> Fn:
    def fn(L, _m):
        df = _df(L, dataset)
        present = [c for c in cols if c in df.columns]
        ok = df[present].notna().all(axis=1) & (len(present) == len(cols))
        return _s(dataset, df, ok)
    return fn


def _unique(dataset: str, cols: list[str]) -> Fn:
    def fn(L, _m):
        df = _df(L, dataset)
        return _s(dataset, df, ~df.duplicated(cols, keep=False))
    return fn


def _robust_z(x: pd.Series, groups) -> pd.Series:
    g = x.groupby(groups)
    med = g.transform("median")
    mad = (x - med).abs().groupby(groups).transform("median") * 1.4826
    return ((x - med) / mad.replace(0, np.nan)).fillna(0.0)


# ---------------------------------------------------------------- AR invoices
def _ar_amount_dates(L, _m):
    i = L["invoices"]
    return _s("invoices", i, (i.amount > 0) & (i.amount_usd > 0) & (i.due_date >= i.issue_date))


def _ar_paid_after_issue(L, _m):
    i = L["invoices"]
    return _s("invoices", i, i.paid_date.isna() | (i.paid_date >= i.issue_date))


def _ar_ccy(L, _m):
    i = L["invoices"]
    return _s("invoices", i, i.currency.isin(CURRENCIES))


def _ar_customer_fk(L, _m):
    i = L["invoices"]
    return _s("invoices", i, i.customer_id.isin(L["customers"].customer_id))


def _ar_terms(L, _m):
    i, c = L["invoices"], L["customers"].drop_duplicates("customer_id").set_index("customer_id")
    return _s("invoices", i, (i.due_date - i.issue_date).dt.days == i.customer_id.map(c.terms_days))


def _ar_fx(L, _m):
    i = L["invoices"]
    exp = i.amount * i.fx_rate_at_issue
    return _s("invoices", i, (i.amount_usd - exp).abs() <= 0.005 * exp.abs() + 0.01)


def _ar_not_future(L, _m):
    i = L["invoices"]
    asof = pd.Timestamp(ASOF)
    return _s("invoices", i, (i.issue_date <= asof) & (i.paid_date.isna() | (i.paid_date <= asof)))


def _ar_size(L, _m):
    i = L["invoices"]
    la = np.log(i.amount_usd.clip(lower=0.01))
    return _s("invoices", i, _robust_z(la, i.customer_id).abs() <= 4)


# ---------------------------------------------------------------- customers / vendors
def _cu_valid(L, _m):
    c = L["customers"]
    return _s("customers", c, c.terms_days.isin([30, 45, 60]) & (c.credit_limit > 0) & c.currency.isin(CURRENCIES))


def _vn_valid(L, _m):
    v = L["vendors"]
    ok = (v.terms_days.between(1, 120) & v.discount_pct.between(0, 10)
          & ((v.discount_pct == 0) | (v.discount_days < v.terms_days)))
    return _s("vendors", v, ok)


# ---------------------------------------------------------------- vendor invoices (AP)
def _lines_sum(vi: pd.DataFrame, field: str | None) -> pd.Series:
    def f(ls):
        if not isinstance(ls, list):
            return np.nan
        return sum(l["qty_lb"] * (l["unit_price"] if field else 1) for l in ls)
    return vi["lines"].map(f)


def _ap_required(L, m):
    vi = L["vendor_invoices"]
    base = _req("vendor_invoices", ["invoice_no", "vendor_id", "po_no", "invoice_date", "received_date",
                                    "due_date", "amount_usd"])(L, m)
    has_lines = vi["lines"].map(lambda ls: isinstance(ls, list) and len(ls) > 0).to_numpy()
    return base & has_lines


def _ap_signed(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, vi.warehouse_signed.fillna(False).astype(bool)
              & vi.driver_signed.fillna(False).astype(bool))


def _ap_amount_dates(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, (vi.amount_usd > 0) & (vi.due_date >= vi.invoice_date))


def _ap_paid_dates(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, vi.paid_date.isna() | (vi.paid_date >= vi.invoice_date))


def _ap_line_sum(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, (_lines_sum(vi, "price") - vi.amount_usd).abs() <= 0.01)


def _ap_usda_band(L, m):
    m = m or {}
    if not any(m.get(k) for k, _, _ in PRICE_BANDS.values()):
        return None
    vi = L["vendor_invoices"]
    ids = record_ids("vendor_invoices", vi)
    ok = np.ones(len(vi), dtype=bool)
    for pos, ls in enumerate(vi["lines"]):
        for l in ls if isinstance(ls, list) else []:
            band = PRICE_BANDS.get(str(l.get("sku", "")).split("-")[0])
            ref = m.get(band[0]) if band else None
            if ref:
                ratio = l["unit_price"] / (float(ref) / 100.0)
                ok[pos] &= band[1] <= ratio <= band[2]
    return pd.Series(ok, index=ids)


def _ap_po_price(L, _m):
    """Every line's $/unit within PRICE_TOL of the PO contract price (lines with no PO price pass)."""
    from engine.data.generator import PO_PRICES  # shortcut: demo PO price master; read ledger['po_prices'] when a real ERP feeds it
    po = L.get("po_prices") or PO_PRICES
    vi = L["vendor_invoices"]
    ok = [all(abs(l["unit_price"] - po[l["sku"]]) <= PRICE_TOL * po[l["sku"]]
              for l in (ls if isinstance(ls, list) else []) if po.get(l.get("sku")))
          for ls in vi["lines"]]
    return _s("vendor_invoices", vi, ok)


def _ap_catch_weight(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi,
              (vi.received_qty_lb - vi.po_qty_lb).abs() <= CATCH_WEIGHT_TOL * vi.po_qty_lb)


def _ap_billed_vs_received(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, _lines_sum(vi, None) <= vi.received_qty_lb * (1 + CATCH_WEIGHT_TOL))


def _ap_terms(L, _m):
    vi, v = L["vendor_invoices"], L["vendors"].drop_duplicates("vendor_id").set_index("vendor_id")
    return _s("vendor_invoices", vi, (vi.due_date - vi.invoice_date).dt.days == vi.vendor_id.map(v.terms_days))


def _ap_tue_thu(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, vi.paid_date.isna() | vi.paid_date.dt.dayofweek.isin([1, 3]))


def _ap_vendor_fk(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, vi.vendor_id.isin(L["vendors"].vendor_id))


def _ap_po_exists(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, vi.po_no.fillna("").astype(str).str.fullmatch(r"PO-\d+"))


def _ap_entry_lag(L, _m):
    vi = L["vendor_invoices"]
    return _s("vendor_invoices", vi, (vi.invoice_date - vi.received_date).dt.days.abs() <= ENTRY_LAG_DAYS)


def _ap_bank_change(L, _m):
    v = L["vendors"]
    if "bank_changed_at" not in v.columns:
        return None
    vi = L["vendor_invoices"]
    changed = pd.to_datetime(v.set_index("vendor_id")["bank_changed_at"], errors="coerce")
    recent = vi.vendor_id.map(changed) >= pd.Timestamp(ASOF) - pd.Timedelta(days=BANK_CHANGE_HOLD_DAYS)
    return _s("vendor_invoices", vi, ~(recent.fillna(False).astype(bool) & (vi.status == "open")))


# ---------------------------------------------------------------- POS / cash / payables
def _pos_valid(L, _m):
    p = L["pos_sales"]
    ok = (p.card_share.between(0, 1) & (p.sales_usd >= 0)
          & (pd.to_datetime(p.settle_date) >= pd.to_datetime(p.date)))
    return _s("pos_sales", p, ok)


def _pos_complete(L, _m):
    """Every store reports every day between its first and last report; missing store-days fail."""
    p = L["pos_sales"]
    d = pd.to_datetime(p.date)
    have = set(record_ids("pos_sales", p))
    ids = [f"{s}:{day:%Y-%m-%d}" for s, g in d.groupby(p.store_id)
           for day in pd.date_range(g.min(), g.max(), freq="D")]
    return pd.Series([i in have for i in ids], index=pd.Index(ids), dtype=bool)


def _pos_outlier(L, _m):
    p = L["pos_sales"]
    d = pd.to_datetime(p.date)
    z = _robust_z(np.log(p.sales_usd.clip(lower=1.0)), [p.store_id, d.dt.dayofweek])
    return _s("pos_sales", p, z.abs() <= 4)


def _cash_gaps(L, _m):
    ch = L["cash_history"]
    d = pd.to_datetime(ch.date)
    full = pd.date_range(d.min(), d.max(), freq="D").strftime("%Y-%m-%d")
    return pd.Series(full.isin(d.dt.strftime("%Y-%m-%d")), index=full)


def _cash_valid(L, _m):
    ch = L["cash_history"]
    return _s("cash_history", ch, np.isfinite(ch.balance_usd.astype(float)))


def _cash_jump(L, _m):
    ch = L["cash_history"]  # generator emits it date-sorted
    z = _robust_z(ch.balance_usd.diff().fillna(0.0), np.zeros(len(ch)))
    return _s("cash_history", ch, z.abs() <= 8)


def _pay_valid(L, _m):
    p = L["payables"]
    ok = (p.amount > 0) & p.due_date.notna() & p.category.isin(["payroll", "rent", "utilities", "tax", "debt"])
    return _s("payables", p, ok)


def _pay_usd(L, _m):
    p = L["payables"]
    usd = p.currency == "USD"
    return _s("payables", p, ~usd | ((p.amount_usd - p.amount).abs() <= 0.01))


# ---------------------------------------------------------------- market (records = series keys)
FX_RANGE = {"EUR": (0.8, 1.6), "GBP": (1.0, 1.8), "JPY": (0.004, 0.012), "USD": (1.0, 1.0)}


def _mkt_fresh(_L, m):
    m = m or {}
    out = {f"source:{s['key']}": not s.get("stale", False) for s in m.get("sources", [])}
    if m.get("report_date"):
        age = np.busday_count(pd.Timestamp(m["report_date"]).date(), pd.Timestamp(ASOF).date())
        out["usda_cutout"] = bool(age <= 3)
    return pd.Series(out, dtype=bool) if out else None


def _mkt_live(_L, m):
    src = (m or {}).get("sources", [])
    return pd.Series({f"source:{s['key']}": bool(s.get("ok")) for s in src}, dtype=bool) if src else None


def _mkt_plausible(_L, m):
    m = m or {}
    out = {f"rate:{k}": 0 <= float(v) <= 15 for k, v in (m.get("rates") or {}).items()}
    out |= {f"tbill:{k}": 0 <= float(v.get("bdr", np.nan)) <= 15 for k, v in (m.get("tbills") or {}).items()}
    out |= {f"fx:{k}": FX_RANGE[k][0] <= float(v) <= FX_RANGE[k][1]
            for k, v in (m.get("fx_spot") or {}).items() if k in FX_RANGE}
    for k, lo, hi in [("usda_beef_choice_cwt", 150, 600), ("usda_pork_cutout_cwt", 50, 200)]:
        if m.get(k) is not None:
            out[k] = lo <= float(m[k]) <= hi
    return pd.Series(out, dtype=bool) if out else None


# ---------------------------------------------------------------- the checklist
C = Check
CHECKS: list[Check] = [
    # AR wholesale invoices
    C("AR-C1", "invoices", "completeness", "major", "Every AR invoice has id, customer, currency, amount, issue and due date.",
      "Backfill the missing field from the ERP invoice header.", tuple(AR_MODELS),
      _req("invoices", ["invoice_id", "customer_id", "currency", "amount", "amount_usd", "issue_date", "due_date"])),
    C("AR-V1", "invoices", "validity", "critical", "Amount is positive and due date is on or after issue date.",
      "Credit notes belong in a separate memo table; fix swapped dates.", tuple(AR_MODELS), _ar_amount_dates),
    C("AR-V2", "invoices", "validity", "critical", "Paid date is never before the issue date.",
      "Re-apply the cash receipt to the right invoice.", tuple(AR_MODELS), _ar_paid_after_issue),
    C("AR-V3", "invoices", "validity", "major", "Currency is one of USD/EUR/GBP/JPY.",
      "Map the ISO code; reject unknown currencies at entry.", ("fx_var", "cash_forecast"), _ar_ccy),
    C("AR-I1", "invoices", "integrity", "critical", "Invoice customer exists in the customer master.",
      "Create the customer record or re-key the invoice.", tuple(AR_MODELS), _ar_customer_fk),
    C("AR-K1", "invoices", "consistency", "major", "Due date minus issue date equals the customer's agreed terms.",
      "Correct the terms on the invoice or update the customer master.", tuple(AR_MODELS), _ar_terms),
    C("AR-A1", "invoices", "accuracy", "major", "USD amount equals invoice amount x FX rate at issue (within 0.5%).",
      "Re-translate at the issue-date reference rate.", ("fx_var", "cash_forecast", "lr"), _ar_fx),
    C("AR-T1", "invoices", "timeliness", "major", "No issue or paid date is later than the as-of date.",
      "Future-dated entries are keying errors; correct the date.", tuple(AR_MODELS), _ar_not_future),
    C("AR-U1", "invoices", "uniqueness", "critical", "Invoice id is unique.",
      "Void the duplicate posting.", tuple(AR_MODELS), _unique("invoices", ["invoice_id"])),
    C("AR-P1", "invoices", "plausibility", "minor", "Invoice size within 4 robust z of the customer's usual size.",
      "Confirm unusually large/small orders with sales before trusting them.", ("lr", "rules", "cash_forecast"), _ar_size),
    # customers
    C("CU-C1", "customers", "completeness", "major", "Customer has name, currency, terms and credit limit.",
      "Complete the customer master before invoicing.", tuple(AR_MODELS),
      _req("customers", ["customer_id", "name", "currency", "terms_days", "credit_limit"])),
    C("CU-V1", "customers", "validity", "major", "Terms are 30/45/60 days, credit limit > 0, known currency.",
      "Fix the master record; non-standard terms need credit approval.", tuple(AR_MODELS), _cu_valid),
    C("CU-U1", "customers", "uniqueness", "critical", "Customer id is unique.",
      "Merge duplicate customer records.", tuple(AR_MODELS), _unique("customers", ["customer_id"])),
    # vendors
    C("VN-C1", "vendors", "completeness", "major", "Vendor has name, terms and remit address.",
      "Complete the vendor master (W-9, remit-to).", tuple(AP_MODELS),
      _req("vendors", ["vendor_id", "name", "terms_days", "address"])),
    C("VN-V1", "vendors", "validity", "major", "Terms 1-120 days; discount 0-10% with a window shorter than terms.",
      "Correct terms against the signed vendor agreement.", ("ap_schedule", "discount_hurdle"), _vn_valid),
    C("VN-U1", "vendors", "uniqueness", "critical", "Vendor id is unique.",
      "Merge duplicate vendor records (duplicate vendors enable double payment).", tuple(AP_MODELS),
      _unique("vendors", ["vendor_id"])),
    # vendor invoices (AP)
    C("AP-C1", "vendor_invoices", "completeness", "major", "Vendor invoice has number, vendor, PO, dates, amount and line items.",
      "Re-scan or re-key the paper invoice.", tuple(AP_MODELS), _ap_required),
    C("AP-C2", "vendor_invoices", "completeness", "critical", "Receiving ticket signed by both warehouse and driver.",
      "Get the signed delivery ticket before paying.", ("payment_run", "ap_schedule"), _ap_signed),
    C("AP-V1", "vendor_invoices", "validity", "critical", "Amount is positive and due date is on or after invoice date.",
      "Fix keying error; credits go through a credit memo.", tuple(AP_MODELS), _ap_amount_dates),
    C("AP-V2", "vendor_invoices", "validity", "major", "Paid date is never before the invoice date.",
      "Re-match the payment to the right invoice.", ("run_rate", "cash_forecast"), _ap_paid_dates),
    C("AP-A1", "vendor_invoices", "accuracy", "critical", "Sum of lines (lb x $/lb) equals invoice total within $0.01.",
      "Recompute extension; request a corrected invoice.", tuple(AP_MODELS), _ap_line_sum),
    C("AP-A2", "vendor_invoices", "accuracy", "major",
      "Beef/pork $/lb within the USDA cutout band (beef 1.0-3.5x choice cutout, pork 1.5-8x pork cutout).",
      "Check the price basis (contract or cutout + adder) and dispute the overcharge.",
      ("payment_run", "run_rate", "ap_price_check"), _ap_usda_band, "meat"),
    C("AP-K1", "vendor_invoices", "consistency", "critical", "Received weight within +-3% of PO weight (catch weight).",
      "File a short-shipment claim / credit memo.", ("payment_run", "ap_schedule", "run_rate"), _ap_catch_weight,
      "meat"),
    C("AP-K2", "vendor_invoices", "consistency", "critical", "Billed weight does not exceed received weight (+3%).",
      "Pay only for received lb; request a credit memo for the difference.", ("payment_run", "ap_schedule"),
      _ap_billed_vs_received),
    C("AP-K3", "vendor_invoices", "consistency", "major", "Due date minus invoice date equals the vendor master terms.",
      "Correct the due date to master terms (or update master).", ("ap_schedule", "cash_forecast"), _ap_terms),
    C("AP-K5", "vendor_invoices", "consistency", "critical",
      f"Billed unit price within {PRICE_TOL:.0%} of the PO contract price (PRICE_VARIANCE).",
      "Short-pay to the PO price and request a credit memo, or get the price change approved by purchasing.",
      ("payment_run", "ap_schedule", "run_rate"), _ap_po_price),
    C("AP-K4", "vendor_invoices", "consistency", "minor", "Payments happen only on Tuesday/Thursday runs (policy).",
      "Investigate off-cycle manual payments.", ("run_rate", "variance"), _ap_tue_thu),
    C("AP-U1", "vendor_invoices", "uniqueness", "critical", "Vendor invoice number appears once across ERP and paper.",
      "Hold both copies; void the duplicate.", ("payment_run", "ap_schedule"), _unique("vendor_invoices", ["invoice_no"])),
    C("AP-U2", "vendor_invoices", "uniqueness", "critical", "No two invoices share vendor + amount + invoice date.",
      "Confirm with the vendor it is not a re-submitted invoice.", ("payment_run", "ap_schedule"),
      _unique("vendor_invoices", ["vendor_id", "amount_usd", "invoice_date"])),
    C("AP-I1", "vendor_invoices", "integrity", "critical", "Invoice vendor exists in the vendor master.",
      "Never pay an unknown vendor; onboard or reject.", tuple(AP_MODELS), _ap_vendor_fk),
    C("AP-I2", "vendor_invoices", "integrity", "critical", "Invoice references a valid PO number.",
      "Hold until purchasing confirms the PO.", ("payment_run", "ap_schedule"), _ap_po_exists),
    C("AP-I3", "vendor_invoices", "integrity", "critical",
      f"Open invoices of a vendor whose bank details changed in the last {BANK_CHANGE_HOLD_DAYS} days are held.",
      "Call the vendor on a known number to verify the change (payment-fraud control).", ("payment_run",),
      _ap_bank_change),
    C("AP-T1", "vendor_invoices", "timeliness", "minor", f"Invoice dated within {ENTRY_LAG_DAYS} days of receipt.",
      "Chase late invoices; accrue received-not-invoiced goods.", ("run_rate", "cash_forecast"), _ap_entry_lag),
    # POS
    C("POS-V1", "pos_sales", "validity", "critical", "Sales >= 0, card share in [0,1], card settle date on/after sale date.",
      "Re-pull the Z-report / processor statement.", tuple(POS_MODELS), _pos_valid),
    C("POS-C1", "pos_sales", "completeness", "major", "Every store reports every day (no missing store-days).",
      "Re-import the missing Z-report; closed days should be explicit zero rows.", tuple(POS_MODELS), _pos_complete),
    C("POS-U1", "pos_sales", "uniqueness", "critical", "One row per store per day.",
      "Drop the double-imported Z-report.", tuple(POS_MODELS), _unique("pos_sales", ["store_id", "date"])),
    C("POS-P1", "pos_sales", "plausibility", "major", "Daily sales within 4 robust z of the store's same-weekday median.",
      "Verify the outlier against the bank deposit before training on it.", tuple(POS_MODELS), _pos_outlier),
    # cash history
    C("CH-C1", "cash_history", "completeness", "major", "Daily balance history has no missing days.",
      "Re-pull the missing bank statement (BAI2/camt.053).", ("variance", "cash_forecast", "trends"), _cash_gaps),
    C("CH-V1", "cash_history", "validity", "critical", "Balance is a finite number.",
      "Re-import the statement.", ("variance", "cash_forecast"), _cash_valid),
    C("CH-P1", "cash_history", "plausibility", "minor", "Daily balance change within 8 robust z of typical moves.",
      "Tie the jump to a known payroll/tax/debt flow or bank error.", ("variance",), _cash_jump),
    # payables
    C("PY-V1", "payables", "validity", "critical", "Amount > 0, due date present, category in the allowed list.",
      "Fix the schedule entry.", ("cash_forecast",), _pay_valid),
    C("PY-A1", "payables", "accuracy", "minor", "USD items: amount_usd equals amount.",
      "Recompute the USD amount.", ("cash_forecast",), _pay_usd),
    # market
    C("MK-T1", "market", "timeliness", "major", "Every market source's data date is fresh (USDA cutout <= 3 business days).",
      "Re-fetch; stale rates block investing proposals.", tuple(MKT_MODELS), _mkt_fresh),
    C("MK-C1", "market", "completeness", "minor", "Every market source fetched live this run (not cached).",
      "Check network / API status.", tuple(MKT_MODELS), _mkt_live),
    C("MK-P1", "market", "plausibility", "critical",
      "Rates 0-15%, FX spot in sane ranges, USDA cutout beef $150-600/cwt and pork $50-200/cwt.",
      "Reject the print; fall back to the last good snapshot.", tuple(MKT_MODELS), _mkt_plausible),
]
