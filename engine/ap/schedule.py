"""Open AP schedule: Tue/Thu pay dates, three-way-match holds, and early-pay discount decisions."""
from __future__ import annotations

from datetime import timedelta

import pandas as pd

from engine.ap.calendar import _d, next_run_dates, payment_date
from engine.ap.matching import find_duplicates, three_way_match


def discount_apr_pct(discount_pct: float, terms_days: int, discount_days: int) -> float:
    """Annualized return of taking an early-pay discount, percent, 365 basis: d/(1-d) * 365/(terms - discount_days)."""
    d = discount_pct / 100
    return d / (1 - d) * 365 / (terms_days - discount_days) * 100


def _dq_detail(check_ids: list[str], bank_changed_at, asof: date) -> str:
    if "AP-I3" in check_ids and pd.notna(bank_changed_at):  # vendor bank-change fraud control
        return (f"vendor bank details changed {(asof - pd.Timestamp(bank_changed_at).date()).days} days ago — "
                "verify by phone before paying")
    return "critical data-quality check(s) failed: " + ", ".join(check_ids)


def build_ap_schedule(vendors: pd.DataFrame, vendor_invoices: pd.DataFrame, asof, deposit_rate: float,
                      tbill_cey_pct: float, po_prices: dict | None = None,
                      dq_hold: dict[str, list[str]] | None = None) -> pd.DataFrame:
    """One row per open vendor invoice. deposit_rate: fraction act/360 (policy); tbill_cey_pct: percent, 365 basis.
    vendors.discount_pct is percent (2.0 for 2/10 net 45). Held rows keep a would-be pay_date but cash_usd = 0.
    dq_hold: {'invoice_no/source': [critical check ids]} from the data-quality gate; those rows are held too."""
    asof = _d(asof)
    first_run = next_run_dates(asof, 1)[0]
    hurdle = max(deposit_rate * 365 / 360 * 100, tbill_cey_pct)   # opportunity cost of paying early
    dups = find_duplicates(vendor_invoices)
    v = vendors.set_index("vendor_id")
    rows = []
    for i, inv in vendor_invoices[vendor_invoices["status"] == "open"].iterrows():
        vend = v.loc[inv["vendor_id"]]
        m = three_way_match(inv, po_prices=po_prices, duplicate_of=dups.get(i))
        hold = m["status"] == "EXCEPTION"
        dq_fail = (dq_hold or {}).get(f"{inv['invoice_no']}/{inv['source']}")
        if dq_fail and not hold:  # critical data-quality failure the 3-way match missed: hold it too (counted once)
            hold = True
            m = {**m, "status": "EXCEPTION", "exceptions": m["exceptions"] + [{
                "code": "DATA_QUALITY", "amount_at_risk_usd": round(float(inv["amount_usd"]), 2),
                "detail": _dq_detail(dq_fail, vend.get("bank_changed_at"), asof)}]}
        pay = max(payment_date(inv["due_date"]), first_run)         # already-late invoices go on the next run
        pct = float(vend["discount_pct"] or 0)
        eligible = take = False
        deadline, apr, saving = None, None, 0.0
        if pct > 0:
            deadline = payment_date(_d(inv["invoice_date"]) + timedelta(days=int(vend["discount_days"])))
            apr = discount_apr_pct(pct, int(vend["terms_days"]), int(vend["discount_days"]))
            eligible = deadline >= first_run
            take = eligible and apr > hurdle and not hold
            if take:
                pay, saving = deadline, m["payable_amount_usd"] * pct / 100
        rows.append({
            "invoice_no": inv["invoice_no"], "vendor_id": inv["vendor_id"], "vendor": vend["name"], "source": inv["source"],
            "invoice_date": pd.Timestamp(inv["invoice_date"]), "received_date": pd.Timestamp(inv["received_date"]),
            "due_date": pd.Timestamp(inv["due_date"]), "pay_date": pd.Timestamp(pay),
            "amount_usd": float(inv["amount_usd"]), "payable_usd": m["payable_amount_usd"],
            "match_status": m["status"], "exceptions": m["exceptions"], "hold": hold,
            "discount": {"eligible": eligible, "pct": pct, "take": take,
                         "deadline": deadline.isoformat() if deadline else None, "saving_usd": round(saving, 2),
                         "annualized_pct": round(apr, 2) if apr is not None else None},
            "saving_usd": round(saving, 2),
            "cash_usd": 0.0 if hold else round(m["payable_amount_usd"] - saving, 2),
        })
    out = pd.DataFrame(rows, columns=["invoice_no", "vendor_id", "vendor", "source", "invoice_date", "received_date",
                                      "due_date", "pay_date", "amount_usd", "payable_usd", "match_status", "exceptions",
                                      "hold", "discount", "saving_usd", "cash_usd"])
    out.attrs.update(asof=asof.isoformat(), hurdle_pct=hurdle)
    return out.sort_values(["pay_date", "invoice_no"], ignore_index=True)


def weekly_outflows(schedule: pd.DataFrame, week_starts) -> list[float]:
    """Scheduled vendor cash-out (held invoices excluded) per 7-day week starting at each week_start."""
    out = []
    for ws in map(pd.Timestamp, week_starts):
        inweek = (schedule["pay_date"] >= ws) & (schedule["pay_date"] < ws + pd.Timedelta(days=7))
        out.append(round(float(schedule.loc[inweek, "cash_usd"].sum()), 2))
    return out


def payment_runs(schedule: pd.DataFrame, n: int = 8) -> list[dict]:
    runs = []
    for d in next_run_dates(schedule.attrs["asof"], n):
        r = schedule[schedule["pay_date"] == pd.Timestamp(d)]
        paid = r[~r["hold"]]
        runs.append({"date": d.isoformat(), "weekday": d.strftime("%a"), "n_invoices": int(len(paid)),
                     "total_usd": round(float(paid["cash_usd"].sum()), 2),
                     "held_usd": round(float(r.loc[r["hold"], "amount_usd"].sum()), 2),
                     "discounts_usd": round(float(paid["saving_usd"].sum()), 2)})
    return runs


def to_json(schedule: pd.DataFrame, n_runs: int = 8) -> dict:
    """Snapshot key 'payables'."""
    runs = payment_runs(schedule, n_runs)
    day = lambda x: pd.Timestamp(x).date().isoformat()
    invoices = [{"invoice_no": r.invoice_no, "vendor": r.vendor, "source": r.source,
                 "invoice_date": day(r.invoice_date), "received_date": day(r.received_date), "due_date": day(r.due_date),
                 "pay_date": day(r.pay_date), "amount_usd": round(r.amount_usd, 2), "payable_usd": r.payable_usd,
                 "match_status": r.match_status, "exceptions": r.exceptions, "hold": bool(r.hold), "discount": r.discount}
                for r in schedule.itertuples()]
    return {"runs": runs, "invoices": invoices, "totals": {
        "open_usd": round(float(schedule["amount_usd"].sum()), 2),
        "held_usd": round(float(schedule.loc[schedule["hold"], "amount_usd"].sum()), 2),
        "next_run_usd": runs[0]["total_usd"] if runs else 0.0,
        "discount_savings_usd": round(float(schedule["saving_usd"].sum()), 2)}}


def projected_purchases(vendors: pd.DataFrame, vendor_invoices: pd.DataFrame, asof, horizon_days: int,
                        hurdle_pct: float, run_rate_weeks: int = 8) -> pd.DataFrame:
    """Meat not yet bought: each vendor's trailing weekly purchases, invoiced evenly Mon-Fri after asof, paid on the
    Tue/Thu run on or before its deadline (the discount deadline, net of discount, when the discount beats the hurdle).
    Returns DataFrame[vendor_id, invoice_date, pay_date (Timestamp), cash_usd]."""
    asof = pd.Timestamp(asof)
    recent = vendor_invoices[(vendor_invoices["invoice_date"] > asof - pd.Timedelta(weeks=run_rate_weeks))
                             & (vendor_invoices["invoice_date"] <= asof)]
    rate = recent.groupby("vendor_id")["amount_usd"].sum() / run_rate_weeks
    days = pd.bdate_range(asof + pd.Timedelta(days=1), asof + pd.Timedelta(days=horizon_days))
    rows = []
    for v in vendors.itertuples():
        daily = float(rate.get(v.vendor_id, 0.0)) / 5
        pct = float(v.discount_pct or 0)
        take = pct > 0 and discount_apr_pct(pct, int(v.terms_days), int(v.discount_days)) > hurdle_pct
        lag, cash = (int(v.discount_days), daily * (1 - pct / 100)) if take else (int(v.terms_days), daily)
        rows += [(v.vendor_id, d, pd.Timestamp(payment_date(d + timedelta(days=lag))), cash) for d in days]
    return pd.DataFrame(rows, columns=["vendor_id", "invoice_date", "pay_date", "cash_usd"])
