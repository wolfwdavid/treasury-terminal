"""Inject realistic meat-ERP data-entry errors into a ledger copy, with ground truth, for the DQ benchmark.

corrupt(ledger, pct, seed) -> (dirty ledger, truth DataFrame[dataset, id, kind]).
pct is a percent (5 = 5% of rows) applied to AR invoices, POS store-days and vendor invoices.
Truth ids use engine.quality.checks.record_ids so they line up with run_checks record scores.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.contracts import SEED
from engine.quality.checks import record_ids

LB_PER_KG = 0.4536
YEAR = pd.Timedelta(days=365)

AR_KINDS = ["missing_due", "missing_paid", "decimal_x10", "decimal_div10", "date_swap", "fk_typo",
            "negative", "future", "duplicate"]
POS_KINDS = ["decimal_x10", "decimal_div10", "negative", "duplicate", "stale", "missing", "future"]
AP_KINDS = ["unit_lb_kg", "paper_dup", "missing_due", "decimal_x10", "fk_typo", "negative", "date_swap"]


def _swap_dm(d: pd.Series) -> pd.Series:
    """Day/month transposition (US vs EU keying); NaT where it would not change or is impossible."""
    ok = d.notna() & (d.dt.day <= 12) & (d.dt.day != d.dt.month)
    out = pd.Series(pd.NaT, index=d.index, dtype="datetime64[ns]")
    out[ok] = pd.to_datetime(pd.DataFrame({"year": d[ok].dt.year, "month": d[ok].dt.day, "day": d[ok].dt.month}))
    return out


def _typo(ids: pd.Series) -> pd.Series:
    return ids.str.replace("0", "O", n=1)          # zero keyed as letter O: breaks the FK


def _pick(df: pd.DataFrame, pct: float, kinds: list[str], rng) -> pd.Series:
    n = int(round(len(df) * pct / 100))
    idx = rng.choice(df.index.to_numpy(), size=n, replace=False)
    return pd.Series(rng.choice(kinds, size=n), index=idx)


def _ar(df: pd.DataFrame, pct, rng):
    df = df.copy()
    k = _pick(df, pct, AR_KINDS, rng)
    swapped = _swap_dm(df.issue_date)
    # kinds that cannot apply to a row (e.g. paid date of an open invoice) fall back to a decimal slip
    k[(k == "date_swap") & swapped.reindex(k.index).isna()] = "decimal_x10"
    k[k.isin(["missing_paid", "future"]) & df.paid_date.reindex(k.index).isna()] = "decimal_x10"
    k[(k == "fk_typo") & ~df.customer_id.reindex(k.index).str.contains("0")] = "decimal_x10"
    at = lambda kind: k.index[k == kind]
    df.loc[at("missing_due"), "due_date"] = pd.NaT
    df.loc[at("missing_paid"), "paid_date"] = pd.NaT
    for kind, f in [("decimal_x10", 10.0), ("decimal_div10", 0.1), ("negative", -1.0)]:
        df.loc[at(kind), ["amount", "amount_usd"]] *= f
    df.loc[at("date_swap"), "issue_date"] = swapped[at("date_swap")]
    df.loc[at("fk_typo"), "customer_id"] = _typo(df.loc[at("fk_typo"), "customer_id"])
    df.loc[at("future"), "paid_date"] += YEAR       # year keyed one ahead
    truth = pd.DataFrame({"id": df.invoice_id.loc[k.index].to_numpy(), "kind": k.to_numpy()})
    return pd.concat([df, df.loc[at("duplicate")]]).reset_index(drop=True), truth


def _pos(df: pd.DataFrame, pct, rng):
    df = df.sort_values(["store_id", "date"]).copy()
    k = _pick(df, pct, POS_KINDS, rng)
    prev = df.groupby("store_id").sales_usd.shift(1)
    k[(k == "stale") & prev.reindex(k.index).isna()] = "decimal_x10"
    at = lambda kind: k.index[k == kind]
    for kind, f in [("decimal_x10", 10.0), ("decimal_div10", 0.1), ("negative", -1.0)]:
        df.loc[at(kind), "sales_usd"] *= f
    df.loc[at("stale"), "sales_usd"] = prev[at("stale")]  # feed re-sent yesterday's Z-report
    df.loc[at("future"), "date"] += YEAR
    ids = record_ids("pos_sales", df)                    # after the date change: the id the checks will see
    truth = pd.DataFrame({"id": pd.Series(ids, index=df.index).loc[k.index].to_numpy(), "kind": k.to_numpy()})
    df = pd.concat([df.drop(at("missing")), df.loc[at("duplicate")]])
    return df.sort_values(["date", "store_id"]).reset_index(drop=True), truth


def _ap(df: pd.DataFrame, pct, rng):
    df = df.copy()
    k = _pick(df, pct, AP_KINDS, rng)
    swapped = _swap_dm(df.invoice_date)
    k[(k == "date_swap") & swapped.reindex(k.index).isna()] = "decimal_x10"
    at = lambda kind: k.index[k == kind]
    df.loc[at("unit_lb_kg"), "received_qty_lb"] = (df.loc[at("unit_lb_kg"), "received_qty_lb"] * LB_PER_KG).round()
    df.loc[at("missing_due"), "due_date"] = pd.NaT
    for kind, f in [("decimal_x10", 10.0), ("negative", -1.0)]:
        df.loc[at(kind), "amount_usd"] *= f
    df.loc[at("fk_typo"), "vendor_id"] = _typo(df.loc[at("fk_typo"), "vendor_id"])
    df.loc[at("date_swap"), "invoice_date"] = swapped[at("date_swap")]
    dup = df.loc[at("paper_dup")].copy()
    dup["source"] = np.where(dup.source == "ERP", "PAPER", "ERP")  # same invoice re-keyed from the other channel
    ids = pd.Series(record_ids("vendor_invoices", df), index=df.index)
    ids[dup.index] = record_ids("vendor_invoices", dup)  # the re-keyed copy is the bad record
    truth = pd.DataFrame({"id": ids.loc[k.index].to_numpy(), "kind": k.to_numpy()})
    return pd.concat([df, dup]).reset_index(drop=True), truth


def corrupt(ledger: dict, pct: float, seed: int = SEED) -> tuple[dict, pd.DataFrame]:
    """-> (dirty copy of ledger, truth DataFrame[dataset, id, kind]); the input ledger is not modified."""
    rng = np.random.default_rng(seed)
    dirty, truth = dict(ledger), []
    for ds, fn in [("invoices", _ar), ("pos_sales", _pos), ("vendor_invoices", _ap)]:
        dirty[ds], t = fn(ledger[ds], pct, rng)
        truth.append(t.assign(dataset=ds))
    return dirty, pd.concat(truth, ignore_index=True)[["dataset", "id", "kind"]]
