"""Run the DQ checklist, score it, and gate records before model training / payment."""
from __future__ import annotations

import time
from typing import Any

import numpy as np
import pandas as pd

from engine.quality.checks import CHECKS, DIMENSIONS, SEVERITY_WEIGHT, Check, record_ids

DATASETS = ["invoices", "customers", "vendor_invoices", "vendors", "pos_sales", "payables", "cash_history", "market"]
CHECK_WEIGHT = {"critical": 3, "major": 2, "minor": 1}
DOWNWEIGHT_BELOW = 0.8
IMPUTE_DATASETS = {"pos_sales"}   # aggregated time series: a record weight does not survive the daily SUM
GATING_POLICY = ("dq_score = 1 - sum of failed-check weights (critical 0.6, major 0.25, minor 0.1), clipped to [0, 1]. "
                 "Record-level datasets (invoices, vendor invoices, ...): any critical failure excludes the record from "
                 f"model training and HOLDs its payment; dq_score < {DOWNWEIGHT_BELOW} keeps it with sample_weight = "
                 "dq_score. Aggregated time series (POS daily sales): critical, flagged (dq_score < "
                 f"{DOWNWEIGHT_BELOW}) and missing store-days are IMPUTED with the store's same-weekday median.")


def _status(c: Check, pass_rate: float) -> str:
    if pass_rate >= c.threshold:
        return "pass"
    return "warn" if c.severity != "critical" and pass_rate >= c.threshold - 0.05 else "fail"


def _grade(score: float) -> str:
    return next(g for g, lo in [("A", 95), ("B", 90), ("C", 80), ("D", 70), ("F", -1)] if score >= lo)


def _score(rows: list[dict]) -> float | None:
    """Severity-weighted mean of each check's pass rate x 100 (one bad record in 5,000 costs 0.02 points, not 55)."""
    rows = [r for r in rows if r["pass_rate"] is not None]
    if not rows:
        return None
    w = np.array([CHECK_WEIGHT[r["severity"]] for r in rows], float)
    return round(float(np.dot(w, [100.0 * r["pass_rate"] for r in rows]) / w.sum()), 1)


def enabled_packs(packs=None) -> set[str]:
    """Industry packs to run: the argument, else policy.json 'industry_packs'. The core pack always runs."""
    if packs is None:
        from engine.forecast.twcf import load_policy
        packs = load_policy().get("industry_packs", [])
    return {"core", *packs}


def _references(m: dict) -> dict:
    return {"usda_beef_choice_cwt": m.get("usda_beef_choice_cwt"), "usda_pork_cutout_cwt": m.get("usda_pork_cutout_cwt"),
            "report_date": m.get("report_date"), "fred": dict(m.get("fred") or {})}


def run_checks(ledger: dict, market_refs: dict | None = None,
               checks: list[Check] = CHECKS, packs=None) -> tuple[dict[str, Any], dict[str, pd.DataFrame]]:
    """-> (quality dict per snapshot contract, {dataset: DataFrame[id, dq_score, failed_check_ids, critical]}).
    packs: industry packs to enable (default: policy.json 'industry_packs'); disabled packs' checks report n/a."""
    m = market_refs or {}
    on = enabled_packs(packs)
    rows, failures = [], {}            # failures[dataset][record id] -> [check ids]
    universe: dict[str, dict] = {}     # dataset -> ordered set of record ids
    for c in checks:
        res = None
        if c.pack in on and (c.dataset == "market" or isinstance(ledger.get(c.dataset), pd.DataFrame)):
            res = c.fn(ledger, m)
        row = {"id": c.id, "dataset": c.dataset, "dimension": c.dimension, "rule": c.rule, "severity": c.severity,
               "threshold": c.threshold, "fix_hint": c.fix_hint, "used_by": list(c.used_by), "pack": c.pack,
               "frameworks": c.frameworks}
        if res is None or len(res) == 0:
            rows.append(row | {"passed": 0, "failed": 0, "pass_rate": None, "status": "n/a", "examples": [],
                               "reason": "pack disabled" if c.pack not in on else "no data or reference"})
            continue
        res = res.fillna(True).astype(bool)
        bad = [str(i) for i in res.index[~res.to_numpy()]]
        n, nf = len(res), len(bad)
        pr = (n - nf) / n
        rows.append(row | {"passed": n - nf, "failed": nf, "pass_rate": round(pr, 4), "status": _status(c, pr),
                           "examples": bad[:5]})
        universe.setdefault(c.dataset, {}).update(dict.fromkeys(map(str, res.index)))
        for rid in bad:
            failures.setdefault(c.dataset, {}).setdefault(rid, []).append(c.id)

    sev = {c.id: c.severity for c in checks}
    record_scores: dict[str, pd.DataFrame] = {}
    for ds, ids in universe.items():
        fails = failures.get(ds, {})
        failed = [fails.get(i, []) for i in ids]
        pen = np.array([sum(SEVERITY_WEIGHT[sev[f]] for f in fl) for fl in failed])
        df = pd.DataFrame({"id": list(ids), "dq_score": np.clip(1.0 - pen, 0.0, 1.0).round(4),
                           "failed_check_ids": failed,
                           "critical": [any(sev[f] == "critical" for f in fl) for fl in failed]})
        df.attrs["dataset"] = ds
        record_scores[ds] = df

    datasets = []
    for ds in DATASETS:
        ds_rows = [r for r in rows if r["dataset"] == ds]
        if not ds_rows:
            continue
        src = ledger.get(ds)
        rs = record_scores.get(ds)
        datasets.append({"name": ds, "rows": int(len(src)) if isinstance(src, pd.DataFrame) else len(universe.get(ds, {})),
                         "score": _score(ds_rows),
                         "critical_failures": int(rs.critical.sum()) if rs is not None else 0})
    dims = [{"name": d, "score": _score([r for r in rows if r["dimension"] == d])} for d in DIMENSIONS]
    overall = _score(rows) or 0.0
    flagged = {ds: rs.critical | (rs.dq_score < DOWNWEIGHT_BELOW) for ds, rs in record_scores.items()}
    excluded = {ds: int(rs.critical.sum()) for ds, rs in record_scores.items() if ds not in IMPUTE_DATASETS}
    down = {ds: int(((rs.dq_score < DOWNWEIGHT_BELOW) & ~rs.critical).sum())
            for ds, rs in record_scores.items() if ds not in IMPUTE_DATASETS}
    imputed = {ds: int(f.sum()) for ds, f in flagged.items() if ds in IMPUTE_DATASETS}
    pack_names = sorted({c.pack for c in checks}, key=lambda p: (p != "core", p))
    n_crit = sum(r["status"] == "fail" and r["severity"] == "critical" for r in rows)
    grade = _grade(overall)
    if n_crit and grade < "C":  # scorecard practice: open critical issues cap the grade regardless of pass rate
        grade = "C"
    quality = {
        "overall": {"score": overall, "grade": grade, "n_checks": len(rows), "n_failed_critical": n_crit,
                    "rag": "red" if n_crit else ("amber" if overall < 95 else "green"),
                    "grade_note": f"capped at C: {n_crit} critical checks failing (affected records held)" if n_crit else ""},
        "packs": [{"name": p, "enabled": p in on, "n_checks": sum(c.pack == p for c in checks)} for p in pack_names],
        "dimensions": dims,
        "datasets": datasets,
        "checks": rows,
        "gating": {"policy": GATING_POLICY, "excluded": excluded, "downweighted": down, "imputed": imputed,
                   "method": {ds: "impute" if ds in IMPUTE_DATASETS else "exclude/down-weight" for ds in record_scores}},
        "benchmark": {"rows": [], "summary": ""},
        "references": _references(m),
    }
    return quality, record_scores


def gate(dataset_df: pd.DataFrame, record_scores_df: pd.DataFrame,
         dataset: str | None = None) -> tuple[pd.DataFrame, pd.Series, list[str]]:
    """-> (rows to train on, sample_weight aligned to kept rows, excluded record ids).

    Rows are matched to scores by record_ids(dataset); without a dataset name the frame's index is the record id.
    Rows with no score get full weight.
    """
    dataset = dataset or record_scores_df.attrs.get("dataset")
    ids = record_ids(dataset, dataset_df) if dataset else dataset_df.index.astype(str)
    rs = record_scores_df.drop_duplicates("id").set_index("id")
    dq = pd.Series(ids.map(rs["dq_score"]), index=dataset_df.index).fillna(1.0).astype(float)
    crit = pd.Series(ids.map(rs["critical"]), index=dataset_df.index).fillna(False).astype(bool)
    weight = dq.where(dq < DOWNWEIGHT_BELOW, 1.0)[~crit]
    return dataset_df[~crit], weight, [str(i) for i in ids[crit.to_numpy()]]


def impute_series(pos: pd.DataFrame, rs: pd.DataFrame, days: pd.DatetimeIndex) -> pd.Series:
    """Gating for an aggregated time series (POS): daily total where excluded (critical), flagged (dq < 0.8) and
    missing store-days are treated as missing and filled with that store's same-weekday median of trusted days."""
    kept, w, _ = gate(pos, rs, "pos_sales")
    trusted = kept[(w >= DOWNWEIGHT_BELOW).to_numpy()]
    cell = trusted.pivot_table(index="date", columns="store_id", values="sales_usd", aggfunc="sum").reindex(days)
    return cell.fillna(cell.groupby(cell.index.dayofweek).transform("median")).sum(axis=1)


if __name__ == "__main__":  # quick look: uv run python -m engine.quality.score
    from engine.data.generator import generate
    L = generate()
    t = time.perf_counter()
    q, _ = run_checks(L)
    print(f"{time.perf_counter() - t:.2f}s", q["overall"])
    for r in q["checks"]:
        if r["status"] != "pass":
            print(r["status"], r["id"], r["failed"], r["examples"])
