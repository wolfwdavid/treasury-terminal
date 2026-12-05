"""Run the DQ checklist, score it, and gate records before model training / payment."""
from __future__ import annotations

import time
from typing import Any

import numpy as np
import pandas as pd

from engine.quality.checks import CHECKS, DIMENSIONS, SEVERITY_WEIGHT, Check, record_ids

DATASETS = ["invoices", "customers", "vendor_invoices", "vendors", "pos_sales", "payables", "cash_history", "market"]
CHECK_WEIGHT = {"critical": 3, "major": 2, "minor": 1}
STATUS_POINTS = {"pass": 100.0, "warn": 60.0, "fail": 0.0}
DOWNWEIGHT_BELOW = 0.8
GATING_POLICY = ("Any critical failure: record is excluded from model training and its payment is HELD. "
                 f"dq_score < {DOWNWEIGHT_BELOW}: kept, trained with sample_weight = dq_score and flagged. "
                 "Otherwise full weight. dq_score = 1 - sum of failed-check weights (critical 0.6, major 0.25, "
                 "minor 0.1), clipped to [0, 1].")


def _status(c: Check, pass_rate: float) -> str:
    if pass_rate >= c.threshold:
        return "pass"
    return "warn" if c.severity != "critical" and pass_rate >= c.threshold - 0.05 else "fail"


def _grade(score: float) -> str:
    return next(g for g, lo in [("A", 90), ("B", 80), ("C", 70), ("D", 60), ("F", -1)] if score >= lo)


def _score(rows: list[dict]) -> float | None:
    rows = [r for r in rows if r["status"] in STATUS_POINTS]
    if not rows:
        return None
    w = np.array([CHECK_WEIGHT[r["severity"]] for r in rows], float)
    return round(float(np.dot(w, [STATUS_POINTS[r["status"]] for r in rows]) / w.sum()), 1)


def _references(m: dict) -> dict:
    return {"usda_beef_choice_cwt": m.get("usda_beef_choice_cwt"), "usda_pork_cutout_cwt": m.get("usda_pork_cutout_cwt"),
            "report_date": m.get("report_date"), "fred": dict(m.get("fred") or {})}


def run_checks(ledger: dict, market_refs: dict | None = None,
               checks: list[Check] = CHECKS) -> tuple[dict[str, Any], dict[str, pd.DataFrame]]:
    """-> (quality dict per snapshot contract, {dataset: DataFrame[id, dq_score, failed_check_ids, critical]})."""
    m = market_refs or {}
    rows, failures = [], {}            # failures[dataset][record id] -> [check ids]
    universe: dict[str, dict] = {}     # dataset -> ordered set of record ids
    for c in checks:
        res = None
        if c.dataset == "market" or isinstance(ledger.get(c.dataset), pd.DataFrame):
            res = c.fn(ledger, m)
        row = {"id": c.id, "dataset": c.dataset, "dimension": c.dimension, "rule": c.rule, "severity": c.severity,
               "threshold": c.threshold, "fix_hint": c.fix_hint, "used_by": list(c.used_by)}
        if res is None or len(res) == 0:
            rows.append(row | {"passed": 0, "failed": 0, "pass_rate": None, "status": "n/a", "examples": []})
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
    excluded = {ds: int(rs.critical.sum()) for ds, rs in record_scores.items()}
    down = {ds: int(((rs.dq_score < DOWNWEIGHT_BELOW) & ~rs.critical).sum()) for ds, rs in record_scores.items()}
    quality = {
        "overall": {"score": overall, "grade": _grade(overall), "n_checks": len(rows),
                    "n_failed_critical": sum(r["status"] == "fail" and r["severity"] == "critical" for r in rows)},
        "dimensions": dims,
        "datasets": datasets,
        "checks": rows,
        "gating": {"policy": GATING_POLICY, "excluded": excluded, "downweighted": down},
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


if __name__ == "__main__":  # quick look: uv run python -m engine.quality.score
    from engine.data.generator import generate
    L = generate()
    t = time.perf_counter()
    q, _ = run_checks(L)
    print(f"{time.perf_counter() - t:.2f}s", q["overall"])
    for r in q["checks"]:
        if r["status"] != "pass":
            print(r["status"], r["id"], r["failed"], r["examples"])
