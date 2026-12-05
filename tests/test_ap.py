from datetime import date

import pandas as pd
import pytest

from engine.ap.calendar import next_run_dates, payment_date
from engine.ap.matching import find_duplicates, three_way_match
from engine.ap.schedule import build_ap_schedule, discount_apr_pct, payment_runs, to_json, weekly_outflows

ASOF = "2026-12-04"  # Friday


def test_note_example_dec5_net45():
    due = pd.Timestamp("2026-12-05") + pd.Timedelta(days=45)
    assert due.date() == date(2027, 1, 19) and due.day_name() == "Tuesday"
    # Mon Jan 18 2027 is MLK day, but Tue Jan 19 is a normal business day -> pay on the due date
    assert payment_date(due) == date(2027, 1, 19)


@pytest.mark.parametrize("due,pay", [
    ("2026-12-12", "2026-12-10"),  # Sat -> Thu
    ("2026-12-14", "2026-12-10"),  # Mon -> previous Thu
    ("2026-12-16", "2026-12-15"),  # Wed -> Tue
    ("2026-12-17", "2026-12-17"),  # Thu -> same day
    ("2026-11-27", "2026-11-24"),  # Fri after Thanksgiving: Thu 11/26 is a holiday -> Tue
    ("2025-12-26", "2025-12-23"),  # Christmas Thu 2025 is a holiday -> Tue
    ("2025-11-12", "2025-11-06"),  # Veterans Day Tue 2025 is a holiday -> previous Thu
])
def test_payment_date_rules(due, pay):
    assert payment_date(due) == date.fromisoformat(pay)


def test_next_run_dates_skip_holidays():
    assert next_run_dates(ASOF, 3) == [date(2026, 12, 8), date(2026, 12, 10), date(2026, 12, 15)]
    assert next_run_dates("2026-12-23", 2) == [date(2026, 12, 24), date(2026, 12, 29)]  # Thu 12/24 is a run day
    assert date(2026, 11, 26) not in next_run_dates("2026-11-20", 3)


def _inv(no="V1", **kw):
    base = dict(invoice_no=no, vendor_id="M1", po_no="PO1", invoice_date="2026-11-20", received_date="2026-11-21",
                due_date="2027-01-04", amount_usd=1000.0, lines=[{"sku": "BRISKET", "desc": "Brisket", "qty_lb": 200, "unit_price": 5.0}],
                po_qty_lb=200, received_qty_lb=200, warehouse_signed=True, driver_signed=True, source="ERP",
                status="open", paid_date=None)
    return {**base, **kw}


def test_match_clean():
    m = three_way_match(_inv(), po_prices={"BRISKET": 5.0})
    assert m == {"status": "MATCHED", "exceptions": [], "payable_amount_usd": 1000.0}


def test_match_short_ship_and_price_variance():
    m = three_way_match(_inv(received_qty_lb=180, lines=[{"sku": "BRISKET", "desc": "", "qty_lb": 200, "unit_price": 5.5}],
                             amount_usd=1100.0), po_prices={"BRISKET": 5.0})
    codes = {e["code"]: e["amount_at_risk_usd"] for e in m["exceptions"]}
    assert m["status"] == "EXCEPTION"
    assert codes == {"SHORT_SHIP": 100.0, "PRICE_VARIANCE": 100.0}
    assert m["payable_amount_usd"] == 900.0  # 180 lb received x $5.00 PO price


def test_match_within_tolerance_and_signatures():
    assert three_way_match(_inv(received_qty_lb=199), po_prices={"BRISKET": 4.95})["status"] == "MATCHED"
    m = three_way_match(_inv(warehouse_signed=False, driver_signed=False))
    assert [e["code"] for e in m["exceptions"]] == ["NO_WAREHOUSE_SIGNATURE", "NO_DRIVER_SIGNATURE"]
    assert m["payable_amount_usd"] == 1000.0


def test_duplicates():
    df = pd.DataFrame([_inv("A", received_date="2026-11-21"),
                       _inv("A-PAPER", received_date="2026-11-25", source="PAPER"),   # same PO + amount
                       _inv("A", received_date="2026-11-26"),                         # same invoice_no
                       _inv("B", po_no="PO2", amount_usd=500.0)])
    assert find_duplicates(df) == {1: "A", 2: "A"}


def _fixture():
    vendors = pd.DataFrame([
        dict(vendor_id="M1", name="Heartland Beef", terms_days=45, discount_pct=0.0, discount_days=0, category="beef"),
        dict(vendor_id="M2", name="Ridge Pork", terms_days=45, discount_pct=2.0, discount_days=10, category="pork"),
    ])
    inv = pd.DataFrame([
        _inv("H1", po_no="PO11", due_date="2026-12-12"),                                                    # pay Thu 12/10
        _inv("H2", po_no="PO12", due_date="2026-12-01"),                                                    # overdue -> next run Tue 12/8
        _inv("H3", po_no="PO13", due_date="2026-12-16", warehouse_signed=False),                            # held
        _inv("P1", vendor_id="M2", po_no="PO9", invoice_date="2026-11-30", due_date="2027-01-14"),  # disc deadline 12/10 -> take
        _inv("P2", vendor_id="M2", po_no="PO8", invoice_date="2026-11-01", due_date="2026-12-16"),  # window missed
        _inv("H0", status="paid", po_no="PO0"),
    ])
    return vendors, inv


def test_schedule_and_runs():
    vendors, inv = _fixture()
    s = build_ap_schedule(vendors, inv, ASOF, deposit_rate=0.035, tbill_cey_pct=3.9)
    assert list(s["invoice_no"]) == ["H2", "H1", "P1", "H3", "P2"]
    r = s.set_index("invoice_no")
    assert r.loc["H2", "pay_date"] == pd.Timestamp("2026-12-08")
    assert r.loc["H3", "hold"] and r.loc["H3", "cash_usd"] == 0
    p1, p2 = r.loc["P1", "discount"], r.loc["P2", "discount"]
    assert p1["take"] and p1["deadline"] == "2026-12-10" and p1["saving_usd"] == 20.0
    assert p1["annualized_pct"] == pytest.approx(discount_apr_pct(2, 45, 10), abs=0.01) and p1["annualized_pct"] > 20
    assert not p2["eligible"] and not p2["take"] and r.loc["P2", "pay_date"] == pd.Timestamp("2026-12-15")

    runs = payment_runs(s, 3)
    assert runs[0] == {"date": "2026-12-08", "weekday": "Tue", "n_invoices": 1, "total_usd": 1000.0, "held_usd": 0.0, "discounts_usd": 0.0}
    assert runs[1] == {"date": "2026-12-10", "weekday": "Thu", "n_invoices": 2, "total_usd": 1980.0, "held_usd": 0.0, "discounts_usd": 20.0}
    assert runs[2]["held_usd"] == 1000.0 and runs[2]["total_usd"] == 1000.0

    assert weekly_outflows(s, ["2026-12-07", "2026-12-14"]) == [2980.0, 1000.0]

    j = to_json(s)
    assert j["totals"] == {"open_usd": 5000.0, "held_usd": 1000.0, "next_run_usd": 1000.0, "discount_savings_usd": 20.0}
    assert set(j["invoices"][0]) == {"invoice_no", "vendor", "source", "invoice_date", "received_date", "due_date", "pay_date",
                                     "amount_usd", "payable_usd", "match_status", "exceptions", "hold", "discount"}
    import json
    json.dumps(j)


def test_discount_not_taken_when_hurdle_higher():
    vendors, inv = _fixture()
    s = build_ap_schedule(vendors, inv, ASOF, deposit_rate=0.035, tbill_cey_pct=30.0)
    assert not s.set_index("invoice_no").loc["P1", "discount"]["take"]


def test_projected_purchases_run_rate_and_run_days():
    from engine.ap.schedule import projected_purchases
    vendors = pd.DataFrame([{"vendor_id": "V1", "terms_days": 45, "discount_pct": 2.0, "discount_days": 10},
                            {"vendor_id": "V2", "terms_days": 30, "discount_pct": 0.0, "discount_days": 0}])
    inv = pd.DataFrame({"vendor_id": ["V1", "V2"], "invoice_date": pd.to_datetime(["2026-12-01", "2026-11-20"]),
                        "amount_usd": [80_000.0, 40_000.0]})
    p = projected_purchases(vendors, inv, "2026-12-04", 14, hurdle_pct=4.32)
    assert all(d.weekday() in (1, 3) for d in p.pay_date) and (p.pay_date > p.invoice_date).all()
    v1, v2 = p[p.vendor_id == "V1"], p[p.vendor_id == "V2"]
    assert len(v1) == 10 and v1.cash_usd.iloc[0] == pytest.approx(80_000 / 8 / 5 * 0.98)   # discount beats the hurdle
    assert v2.cash_usd.iloc[0] == pytest.approx(40_000 / 8 / 5)
    assert ((v1.pay_date - v1.invoice_date).dt.days <= 10).all() and ((v2.pay_date - v2.invoice_date).dt.days <= 30).all()
    p_hi = projected_purchases(vendors, inv, "2026-12-04", 14, hurdle_pct=50.0)    # hurdle above 21%: pay at terms, gross
    assert p_hi[p_hi.vendor_id == "V1"].cash_usd.iloc[0] == pytest.approx(80_000 / 8 / 5)
