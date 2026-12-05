"""Synthetic, seeded ledger for Prime Cut Provisions: 6 retail butcher stores + a wholesale arm (SPEC 3b).
Deterministic for a given seed; runs in about a second.

Cash in:  retail POS sales (`pos_sales`, card settles T+1/T+2 business days, cash same day)
          + wholesale AR (`customers`/`invoices`: restaurants, hotels, caterers, schools, co-ops).
Cash out: meat vendor invoices (`vendors`/`vendor_invoices`, paid only on Tue/Thu runs, see engine.ap.calendar)
          + `payables` (payroll, bonus, rent, utilities, tax, debt).
History uses fixed FX rates (USD per 1 unit), passed in via `fx` or FX_HIST below, so amount_usd is stable.
The payables table spans history AND the next 16 weeks: rows with due_date <= asof are already paid,
rows after asof are the scheduled outflows the forecast consumes. Vendor AP is NOT in payables.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.ap.calendar import payment_date
from engine.contracts import ASOF, SEED, Ledger
from engine.forecast.sales import holiday_dates

FX_HIST = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "JPY": 0.0067}
CCY_SHARE = {"USD": 0.70, "EUR": 0.15, "GBP": 0.10, "JPY": 0.05}
TARGET_INVOICES = 3500       # includes a 90-day warm-up before the window so AR starts at steady state
WARMUP_DAYS = 90
IDLE_TARGET_USD = 8_000_000      # opening_cash = 2-week buffer + this (story: "invest all idle cash" gets blocked)
BUFFER_WEEKS = 2
SURPLUS_WEEKLY = 50_000      # steady-state operating surplus so history drifts gently upward
VENDOR_WARMUP_WEEKS = 8      # purchases before the window so early-window payment runs exist

NAMES = [  # wholesale accounts; the first three carry the planted stories
    "Halcyon Hospitality Group", "Northwind Catering", "Kaito Foods KK", "Bramblecote Bistro Group",
    "Larkspur Steakhouse", "Ironvale School District", "Quillon Hotels & Resorts", "Saltmarsh Grill",
    "Tessaract Food Co-op", "Ambergate Hotels", "Copperline Diners", "Fennwick University Dining",
    "Gildhall Banquets", "Harrowgate Country Club", "Juniper Ridge Grocers Co-op", "Kestrel Airline Catering",
    "Lumenfield Hospital Food Svcs", "Marlow & Pike Chophouse", "Nettlebrook BBQ Co.", "Oakhurst Smokehouse",
    "Pellucid Meal Kits", "Ravensholm Brewpub", "Silverbirch Senior Living", "Thornbury Taverns",
    "Umberleigh Deli Group", "Vantor Event Catering", "Westerly Cruise Provisions", "Yarrowfield Market Co-op",
    "Zephyr Burger Co.", "Ashcombe Golf Club", "Bellwether Stadium Concessions", "Corriveau Brasserie",
    "Dunmore Gastropubs", "Elderwood Lodge", "Foxley Ramen House", "Glenhaven Retirement Villages",
    "Hollins Corporate Dining", "Isola Trattoria Group", "Brightwater Poke", "Mossgiel Butchery Supply",
]
HALCYON, NORTHWIND, KAITO = 0, 1, 2

STORES = ["Riverside", "Oak Park", "Downtown Market", "Westgate", "Cedar Hills", "Lakeshore"]
DOW_MULT = np.array([0.75, 0.80, 0.85, 0.95, 1.25, 1.45, 1.00])          # Mon..Sun
HOLIDAY_PRE = {"thanksgiving": 1.6, "christmas": 1.5, "july4": 1.35, "memorial": 1.3, "labor": 1.3, "easter": 1.15}
HOLIDAY_DAY = {"thanksgiving": 0.0, "christmas": 0.0, "july4": 0.9}       # stores closed Thanksgiving + Christmas

# vendor_id: (name, category, terms_days, discount_pct, discount_days, share of vendor spend, address)
VENDORS = {
    "V01": ("Heartland Beef Packers", "beef", 45, 0.0, 0, 0.26, "2100 Packinghouse Rd, Dodge City, KS 67801"),
    "V02": ("High Plains Angus Ranch", "beef", 45, 2.0, 10, 0.14, "47 County Rd 12, Greeley, CO 80631"),
    "V03": ("Prairie Gold Beef", "beef", 30, 0.0, 0, 0.10, "900 Railyard Ave, Grand Island, NE 68801"),
    "V04": ("Gulf Coast Pork Co.", "pork", 45, 2.0, 10, 0.12, "315 Bayou Industrial Dr, Lafayette, LA 70508"),
    "V05": ("Smoky Hollow Sausage", "pork", 45, 0.0, 0, 0.06, "18 Hollow Creek Rd, Lexington, NC 27292"),
    "V06": ("Blue Ridge Poultry", "poultry", 30, 0.0, 0, 0.12, "620 Shenandoah Pkwy, Harrisonburg, VA 22801"),
    "V07": ("Delmarva Farms Poultry", "poultry", 45, 0.0, 0, 0.07, "11 Hatchery Ln, Salisbury, MD 21801"),
    "V08": ("Cascade Lamb & Veal", "lamb", 45, 0.0, 0, 0.06, "4400 Valley Mill Rd, Yakima, WA 98901"),
    "V09": ("Keystone Packaging Supply", "packaging", 30, 0.0, 0, 0.04, "75 Converter Way, Allentown, PA 18109"),
    "V10": ("ColdChain Freight Lines", "freight", 30, 0.0, 0, 0.03, "1 Reefer Plaza, Joliet, IL 60431"),
}
# contract (PO) prices per lb; every invoice bills these unless a price variance is planted
SKUS = {
    "beef": [("BF-RIB-112A", "Beef ribeye roll, lip-on, choice", 11.85), ("BF-STRP-180", "Strip loin, boneless, choice", 9.60),
             ("BF-BRS-120", "Brisket, whole packer", 5.65), ("BF-GRD-8020", "Ground beef 80/20, 10 lb chubs", 4.10),
             ("BF-CHK-116", "Chuck roll, boneless", 5.20)],
    "pork": [("PK-LOIN-410", "Pork loin, boneless", 3.15), ("PK-BUTT-406", "Pork butt, bone-in", 2.25),
             ("PK-BLY-409", "Pork belly, skin-on", 4.80), ("PK-BRAT", "Bratwurst, fresh links", 3.90)],
    "poultry": [("PO-BRST-BL", "Chicken breast, boneless skinless", 2.95), ("PO-WING-J", "Chicken wings, jumbo", 3.40),
                ("PO-THGH-BL", "Chicken thighs, boneless", 2.35), ("PO-TRKY-WH", "Whole turkey, 16-20 lb", 1.85)],
    "lamb": [("LB-RACK-FR", "Lamb rack, frenched", 16.40), ("LB-LEG-BL", "Lamb leg, boneless", 8.75),
             ("VL-CUT-SC", "Veal cutlets, scaloppine", 14.20)],
    "packaging": [("PKG-PAPER-18", "Butcher paper, 18 in rolls", 1.95), ("PKG-TRAY", "Foam meat trays, case weight", 2.60),
                  ("PKG-VAC-3M", "Vacuum bags, 3 mil", 3.10)],
    "freight": [("FRT-REEFER", "Refrigerated LTL freight, per lb", 0.14), ("FRT-FUEL", "Fuel surcharge, per lb", 0.03)],
}
BANK_CHANGED_VENDOR = "V07"
PO_PRICES = {sku: price for rows in SKUS.values() for sku, _, price in rows}
SIGNERS = ["M. Alvarez", "R. Patel", "J. Brooks", "D. Kowalski", "T. Nguyen", "S. Okafor", "L. Romero", "K. Walsh"]


def month_index(dates: pd.Series, asof: str = ASOF, months: int = 24) -> pd.Series:
    """1-based month of the history window (1 = oldest, `months` = latest)."""
    start = pd.Timestamp(asof) - pd.DateOffset(months=months)
    return ((dates - start).dt.days // 30.4375 + 1).clip(1, months).astype(int)


def pos_receipts(pos: pd.DataFrame) -> pd.Series:
    """Daily retail cash-in: the cash share lands on the sale date, the card share on settle_date."""
    cash = (pos.sales_usd * (1 - pos.card_share)).groupby(pos.date).sum()
    card = (pos.sales_usd * pos.card_share).groupby(pos.settle_date).sum()
    return cash.add(card, fill_value=0.0)


def vendor_payment(vendor_invoices: pd.DataFrame, vendors: pd.DataFrame) -> pd.DataFrame:
    """Payment run (Tue/Thu, never after the deadline) and cash for each invoice, taking every early-pay discount:
    pay_date = run on/before invoice_date + discount_days (pay_usd net of discount), else on/before due_date."""
    v = vendors.set_index("vendor_id").loc[vendor_invoices.vendor_id]
    disc = v.discount_pct.to_numpy() > 0
    deadline = np.where(disc, vendor_invoices.invoice_date + pd.to_timedelta(v.discount_days.to_numpy(), unit="D"),
                        vendor_invoices.due_date)
    runs = {d: pd.Timestamp(payment_date(d)) for d in pd.unique(deadline)}
    return pd.DataFrame({"pay_date": [runs[d] for d in deadline],
                         "pay_usd": (vendor_invoices.amount_usd * (1 - v.discount_pct.to_numpy() / 100)).round(2).to_numpy()},
                        index=vendor_invoices.index)


def _pos_sales(rng, start: pd.Timestamp, asof_ts: pd.Timestamp) -> pd.DataFrame:
    days = pd.date_range(start.normalize(), asof_ts, freq="D")
    lift = np.ones(len(days))
    for y in range(days[0].year, days[-1].year + 1):
        for h, d in holiday_dates(y).items():
            lag = (d - days).days.to_numpy()
            lift[(lag >= 1) & (lag <= 3)] *= HOLIDAY_PRE.get(h, 1.0)   # shopping days before the holiday
            lift[lag == 0] *= HOLIDAY_DAY.get(h, 1.0)
    summer = 1 + 0.08 * np.cos(2 * np.pi * (days.dayofyear.to_numpy() - 190) / 365.25)   # grilling season
    growth = 1.035 ** ((days - days[0]).days.to_numpy() / 365.25)
    shape = DOW_MULT[days.weekday] * lift * summer * growth
    level = rng.uniform(25_000, 45_000, len(STORES)) / shape.mean()     # ~$25-45k average per store-day
    n = len(days)
    out = []
    for k, name in enumerate(STORES):
        lag = rng.choice([1, 2], n, p=[0.7, 0.3])                        # card batches: T+1 or T+2 business days
        out.append(pd.DataFrame({
            "date": days, "store_id": f"S{k + 1}", "store_name": f"Prime Cut {name}",
            "sales_usd": np.round(level[k] * shape * rng.lognormal(0, 0.07, n), 2),
            "card_share": np.round(np.clip(rng.normal(0.86, 0.02, n), 0.75, 0.95), 3),
            "settle_date": pd.to_datetime(np.busday_offset(days.values.astype("datetime64[D]"), lag, roll="forward")),
        }))
    return pd.concat(out, ignore_index=True)


def _vendor_invoices(rng, weekly_target: pd.Series, asof_ts: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Purchases sized so each vendor's payment week (purchase week + its pay lag) gets its share of weekly_target."""
    vendors = pd.DataFrame([dict(vendor_id=k, name=n, category=c, terms_days=t, discount_pct=dp, discount_days=dd, address=a)
                            for k, (n, c, t, dp, dd, _, a) in VENDORS.items()])
    weeks = weekly_target.index[weekly_target.index <= asof_ts]
    rows = []
    for vid, (name, cat, terms, dpct, ddays, share, _) in VENDORS.items():
        lag = round((ddays if dpct else terms) / 7)
        target = share * weekly_target.shift(-lag).reindex(weeks).to_numpy()
        prefix = "".join(w[0] for w in name.replace("&", "").split()).upper()
        no = int(rng.integers(10_000, 60_000))
        for wk, tgt in zip(weeks, target):
            cnt = int(rng.integers(3, 7))
            for day, amt in zip(rng.integers(0, 5, cnt), tgt / cnt * rng.lognormal(-0.03, 0.25, cnt)):
                inv_date = wk + pd.Timedelta(days=int(day))
                if inv_date > asof_ts:
                    continue
                skus = [SKUS[cat][j] for j in rng.choice(len(SKUS[cat]), min(len(SKUS[cat]), int(rng.integers(1, 4))), replace=False)]
                lines = [{"sku": s, "desc": d, "qty_lb": max(10, int(round(a / p, -1))), "unit_price": p}
                         for (s, d, p), a in zip(skus, amt * rng.dirichlet(np.ones(len(skus))))]
                qty = sum(ln["qty_lb"] for ln in lines)
                no += 1
                rows.append({"invoice_no": f"{prefix}-{no}", "vendor_id": vid, "invoice_date": inv_date,
                             "received_date": min(inv_date + pd.Timedelta(days=int(rng.integers(0, 3))), asof_ts),
                             "due_date": inv_date + pd.Timedelta(days=terms), "amount_usd": _total(lines), "lines": lines,
                             "po_qty_lb": qty, "received_qty_lb": qty, "warehouse_signed": True, "driver_signed": True,
                             "source": "PAPER" if rng.random() < 0.15 else "ERP"})
    vi = pd.DataFrame(rows).sort_values(["invoice_date", "vendor_id"], kind="stable", ignore_index=True)
    vi.insert(2, "po_no", [f"PO-{40_001 + k}" for k in range(len(vi))])
    return vendors, vi


def _total(lines: list[dict]) -> float:
    return round(sum(ln["qty_lb"] * ln["unit_price"] for ln in lines), 2)


def _plant_exceptions(vi: pd.DataFrame, asof_ts: pd.Timestamp) -> pd.DataFrame:
    """Four realistic exceptions on the latest open invoice of four vendors; a clean PAPER invoice from V03."""
    def latest(vid):
        return vi.index[(vi.vendor_id == vid) & vi.paid_date.isna()][-1]

    i = latest("V08")                                        # short shipment: billed 500 lb, warehouse counted 460
    sku, desc, price = SKUS["lamb"][0]
    vi.at[i, "lines"] = [{"sku": sku, "desc": desc, "qty_lb": 500, "unit_price": price}]
    vi.loc[i, ["po_qty_lb", "received_qty_lb", "source"]] = [500, 460, "PAPER"]
    i = latest("V01")                                        # price variance: first line billed +6% over PO
    vi.at[i, "lines"] = [{**ln, "unit_price": round(ln["unit_price"] * 1.06, 2)} if k == 0 else ln
                         for k, ln in enumerate(vi.at[i, "lines"])]
    i = latest("V06")                                        # paper receipt never signed by the warehouse
    vi.loc[i, ["warehouse_signed", "source"]] = [False, "PAPER"]
    vi.loc[latest("V03"), "source"] = "PAPER"                # the clean paper invoice
    vi["amount_usd"] = vi.lines.map(_total)
    i = latest("V04")                                        # same invoice keyed twice: ERP + re-keyed paper copy
    dup = vi.loc[[i]].assign(source="PAPER", received_date=min(vi.at[i, "received_date"] + pd.Timedelta(days=3), asof_ts))
    vi.loc[i, "source"] = "ERP"
    return pd.concat([vi, dup], ignore_index=True)


def paper_invoices(ledger: Ledger) -> list[dict]:
    """The three open PAPER invoices for the intake demo: clean, short-shipment, missing warehouse signature."""
    vi, vendors = ledger["vendor_invoices"], ledger["vendors"].set_index("vendor_id")
    paper = vi[(vi.status == "open") & (vi.source == "PAPER")]
    pick = [paper[paper.vendor_id == v].index[-1] for v in ("V03", "V08", "V06")]
    out = []
    for k, i in enumerate(pick):
        r, v = vi.loc[i], vendors.loc[vi.at[i, "vendor_id"]]
        terms = f"{v.discount_pct:g}/{v.discount_days} Net {v.terms_days}" if v.discount_pct else f"Net {v.terms_days}"
        out.append({
            "invoice_no": r.invoice_no, "vendor_id": r.vendor_id, "vendor": {"name": v["name"], "address": v.address},
            "po_no": r.po_no, "invoice_date": r.invoice_date.date().isoformat(),
            "received_date": r.received_date.date().isoformat(), "due_date": r.due_date.date().isoformat(), "terms": terms,
            "amount_usd": float(r.amount_usd), "lines": r.lines, "po_qty_lb": int(r.po_qty_lb),
            "received_qty_lb": int(r.received_qty_lb), "warehouse_signed": bool(r.warehouse_signed),
            "driver_signed": bool(r.driver_signed), "warehouse_signer": SIGNERS[2 * k] if r.warehouse_signed else "",
            "driver_signer": SIGNERS[2 * k + 1] if r.driver_signed else "", "source": r.source, "status": r.status,
            "paid_date": None,
        })
    return out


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
        add("utilities", pd.date_range(start, end, freq="MS") + pd.Timedelta(days=int(d) - 1), amt)  # power (refrigeration), gas, water, waste
    tax = [t for y in range(start.year, end.year + 1) for t in pd.to_datetime([f"{y}-01-15", f"{y}-04-15", f"{y}-06-15", f"{y}-09-15"])]
    add("tax", [t for t in tax if start <= t <= end], 1_800_000)          # quarterly estimated tax; Jan 15 lands in week 6
    add("debt", pd.date_range(start, end, freq="MS") + pd.Timedelta(days=19), 160_000)
    add("debt", [t for y in range(start.year, end.year + 1) if start <= (t := pd.Timestamp(f"{y}-01-20")) <= end],
        2_000_000)                                                          # annual term-loan principal; week 7
    payables = pd.concat(items).sort_values(["due_date", "category"], kind="stable").reset_index(drop=True)
    payables = payables[(payables.due_date >= start) & (payables.due_date <= end)].reset_index(drop=True)
    payables["amount_usd"] = payables.amount * payables.currency.map(fx)
    payables.insert(0, "item_id", [f"P-{k + 1:06d}" for k in range(len(payables))])

    # ------------------------------------------------------------ retail POS + meat vendor AP
    rng2 = np.random.default_rng([seed, 1])   # separate stream: the AR draws above stay identical
    pos_sales = _pos_sales(rng2, start, asof_ts)
    # vendor payments track cash-in (wholesale billing lagged ~6 weeks + retail sales) so history stays balanced
    fixed_weekly = float(payables.amount_usd.sum()) / ((end - start).days / 7)
    wk = pd.date_range(start - pd.Timedelta(weeks=VENDOR_WARMUP_WEEKS), end, freq="W-MON")
    partial = asof_ts - pd.Timedelta(days=7)                               # current week is partial
    monday = invoices.issue_date - pd.to_timedelta(invoices.issue_date.dt.weekday, unit="D")
    billing = invoices.groupby(monday).amount_usd.sum()
    billing = billing.reindex(pd.date_range(billing.index.min(), wk[-1], freq="W-MON"), fill_value=0.0)
    billing[billing.index > partial] = np.nan
    ar_in = billing.rolling(8, min_periods=4).mean().shift(6).ffill().reindex(wk).bfill()
    pos_wk = pos_sales.groupby(pos_sales.date - pd.to_timedelta(pos_sales.date.dt.weekday, unit="D")).sales_usd.sum()
    pos_in = pos_wk[pos_wk.index <= partial].rolling(8, min_periods=1).mean().reindex(wk).ffill().bfill()
    target = (ar_in + pos_in - fixed_weekly - SURPLUS_WEEKLY).clip(lower=100_000)
    vendors, vi = _vendor_invoices(rng2, target, asof_ts)
    pay = vendor_payment(vi, vendors)
    vi["paid_date"] = pay.pay_date.where(pay.pay_date <= asof_ts)
    vi = _plant_exceptions(vi, asof_ts)
    # payment-fraud scenario: one vendor's remit-to bank account was changed 3 days ago (AP-I3 holds its open invoices)
    vendors["bank_changed_at"] = pd.Series(pd.NaT, index=vendors.index, dtype="datetime64[ns]")
    vendors.loc[vendors.vendor_id == BANK_CHANGED_VENDOR, "bank_changed_at"] = asof_ts.normalize() - pd.Timedelta(days=3)
    vi["status"] = np.where(vi.paid_date.notna(), "paid", "open")
    vendor_invoices = vi[["invoice_no", "vendor_id", "po_no", "invoice_date", "received_date", "due_date", "amount_usd",
                          "lines", "po_qty_lb", "received_qty_lb", "warehouse_signed", "driver_signed", "source",
                          "status", "paid_date"]]

    # ------------------------------------------------------------ opening cash + history
    paid = vendor_invoices[vendor_invoices.status == "paid"]
    vendor_out = vendor_payment(paid, vendors).groupby("pay_date").pay_usd.sum()
    vendor_weekly = vendor_out[vendor_out.index > asof_ts - pd.Timedelta(weeks=8)].sum() / 8
    fwd = payables[(payables.due_date > asof_ts) & (payables.due_date < asof_ts + pd.Timedelta(days=3 + 7 * 13))]
    buffer = BUFFER_WEEKS * (fwd.amount_usd.sum() / 13 + vendor_weekly)   # vendor AP at its recent weekly run rate
    opening_cash = round(buffer + IDLE_TARGET_USD, -3)

    days = pd.date_range(start.normalize(), asof_ts, freq="D")
    inflow = (invoices.dropna(subset=["paid_date"]).groupby("paid_date").amount_usd.sum().reindex(days, fill_value=0.0)
              + pos_receipts(pos_sales).reindex(days, fill_value=0.0))
    outflow = (payables[payables.due_date <= asof_ts].groupby("due_date").amount_usd.sum().reindex(days, fill_value=0.0)
               + vendor_out.reindex(days, fill_value=0.0))
    net = inflow - outflow
    after = net[::-1].cumsum()[::-1].shift(-1, fill_value=0.0)  # net flow strictly after each day
    cash_history = pd.DataFrame({"date": days, "balance_usd": (opening_cash - after).to_numpy()})

    return Ledger(customers=customers, invoices=invoices, payables=payables, opening_cash=float(opening_cash),
                  cash_history=cash_history, pos_sales=pos_sales, vendors=vendors, vendor_invoices=vendor_invoices)


if __name__ == "__main__":   # uv run python -m engine.data.generator  -> data/samples/paper_invoices.json
    import json
    from pathlib import Path

    out = Path(__file__).resolve().parents[2] / "data" / "samples" / "paper_invoices.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"invoices": paper_invoices(generate())}, indent=2), encoding="utf-8")
    print(out)
