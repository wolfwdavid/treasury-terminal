"""Does the DQ checklist make the models better? Corrupt the ledger, train with and without gating, score on CLEAN data.

benchmark(ledger, pcts, seed) -> {rows, recall, summary}
  rows: [{corruption_pct, model, metric, no_gating, with_gating}]
    - ar_ontime_lr  AUC / Brier: the ensemble's logistic scorer (the learned component that takes sample weights),
      trained on invoices labelled at the holdout cutoff, scored on the clean holdout window (same windows as
      engine.scoring.ensemble).
    - pos_sales     MAPE: the engine.forecast.sales regression, trained on daily totals before the last 56 days,
      scored on the clean last 56 days (same split as sales.backtest). The model sees daily totals, so a day
      weighs as its worst store-row (critical -> 0, dq < 0.8 -> dq).
    - pos_sales_impute_flagged  MAPE: same model, but excluded/flagged/missing store-days are replaced by the
      store's same-weekday median. Finding: a 10x decimal slip is only a 'major' plausibility failure, so the
      policy keeps it at weight 0.75 and it still dominates the day's SUM; record weights do not survive
      aggregation. Imputing flagged cells is what recovers near-clean MAPE.
    - 13-week cash forecast: skipped (needs the full pipeline per run; too slow for the 60s budget).
  ar_ontime_lr finding: gate training rows but keep every record in the history features (see _ar_fit).
  no_gating = train on the dirty data as-is (rows a trainer cannot use at all, e.g. unknown customer, are dropped
  and NaN features zero-filled, as any naive pipeline must). with_gating = run_checks on the dirty data, drop
  critical records, weight the rest by dq_score (< 0.8) via gate().
  recall: share of injected corruptions whose record fails at least one check, per dataset and kind.

CLI: uv run python -m engine.quality.bench   (prints a table, writes out/quality_bench.json for the pipeline)
"""
from __future__ import annotations

import json
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss, roc_auc_score

from engine.contracts import ASOF, SEED
from engine.forecast.sales import HOLDOUT_DAYS, _daily_total, _design, _mape
from engine.quality.corrupt import corrupt
from engine.quality.score import DOWNWEIGHT_BELOW, gate, run_checks
from engine.scoring.ensemble import HOLDOUT_DUE_DAYS
from engine.scoring.features import FEATURES, build_features, labels
from engine.scoring.logistic import LogisticScorer

OUT_PATH = Path(__file__).resolve().parents[2] / "out" / "quality_bench.json"
PCTS = (0, 5, 10, 20)


# ---------------------------------------------------------------- AR on-time
def _ar_holdout(ledger, asof):
    asof = pd.Timestamp(asof)
    inv = ledger["invoices"][ledger["invoices"].issue_date <= asof].copy()
    inv["paid_date"] = inv.paid_date.where(inv.paid_date <= asof)
    cutoff = asof - pd.Timedelta(days=HOLDOUT_DUE_DAYS[0])
    y = labels(inv, asof)
    ho = (inv.due_date > cutoff) & (inv.due_date <= asof - pd.Timedelta(days=HOLDOUT_DUE_DAYS[1])) & y.notna()
    F = build_features(inv, ledger["customers"])
    return F[ho][FEATURES], y[ho].to_numpy(), cutoff


def _ar_fit(inv, customers, cutoff, rs=None) -> LogisticScorer:
    """Train on invoices labelled at `cutoff`. With record scores `rs`, gate the TRAINING ROWS only: history
    features are still built from every record. Dropping records from history too shifts n_prior/utilization
    versus serving-time features and made AUC and Brier worse (measured)."""
    inv = inv[inv.customer_id.isin(customers.customer_id) & (inv.issue_date <= cutoff)]  # no master row = no features
    y = labels(inv, cutoff)
    F = build_features(inv, customers).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    tr, w = y.notna(), None
    if rs is not None:
        kept, weight, _ = gate(inv, rs, "invoices")
        tr &= inv.index.isin(kept.index)
        w = weight.reindex(inv.index)[tr].to_numpy()
    m = LogisticScorer()
    m.fit(F[tr], y[tr])  # same pipeline config as production, then refit with weights
    m.model.fit(F[tr][FEATURES], y[tr], logisticregression__sample_weight=w)
    return m


def _ar_metrics(m, Xh, yh):
    p = m.predict(Xh)
    return {"AUC": float(roc_auc_score(yh, p)), "Brier": float(brier_score_loss(yh, p))}


# ---------------------------------------------------------------- POS sales
def _pos_mape(y_train: pd.Series, w: np.ndarray, y_test: pd.Series) -> float:
    """sales._fit with per-day weights (weighted least squares on log1p sales)."""
    t0 = y_train.index[0]
    ly = np.log1p(y_train.to_numpy().astype(float))
    ok = np.isfinite(ly) & (w > 0)                      # log1p of a negative total is unusable
    X = _design(y_train.index, t0)[0]
    sw = np.sqrt(w[ok])
    beta = np.linalg.lstsq(X[ok] * sw[:, None], ly[ok] * sw, rcond=None)[0]
    pred = np.expm1(_design(y_test.index, t0)[0] @ beta)
    return _mape(y_test.to_numpy(), pred)


def _pos_day_weight(rs: pd.DataFrame, dates: pd.DatetimeIndex) -> np.ndarray:
    """A daily total is only as good as its worst store-row: excluded (critical) -> 0, dq < 0.8 -> dq, else 1.
    Built from record scores, not gate(), so missing store-days (no row to gate) also count."""
    w = np.where(rs.critical, 0.0, np.where(rs.dq_score < DOWNWEIGHT_BELOW, rs.dq_score, 1.0))
    day = pd.Series(w, index=pd.to_datetime(rs.id.str.split(":").str[1])).groupby(level=0).min()
    return day.reindex(dates).fillna(1.0).to_numpy()


def _pos_imputed_total(pos: pd.DataFrame, rs: pd.DataFrame, days: pd.DatetimeIndex) -> pd.Series:
    """Daily total where excluded (critical), flagged (dq < 0.8) and missing store-days are treated as missing
    and filled with that store's same-weekday median of the trusted store-days."""
    kept, w, _ = gate(pos, rs, "pos_sales")
    trusted = kept[(w >= DOWNWEIGHT_BELOW).to_numpy()]
    cell = trusted.pivot_table(index="date", columns="store_id", values="sales_usd", aggfunc="sum").reindex(days)
    return cell.fillna(cell.groupby(cell.index.dayofweek).transform("median")).sum(axis=1)


# ---------------------------------------------------------------- driver
def _recall(truth: pd.DataFrame, rs: dict) -> pd.DataFrame:
    flagged = {ds: set(df.id[df.failed_check_ids.str.len() > 0]) for ds, df in rs.items()}
    return truth.assign(caught=[i in flagged.get(ds, set()) for ds, i in zip(truth.dataset, truth.id)])


def benchmark(ledger: dict | None = None, pcts=PCTS, seed: int = SEED, asof: str = ASOF) -> dict:
    with warnings.catch_warnings(), np.errstate(all="ignore"):  # dirty rows (NaT, negatives) are expected to warn
        warnings.simplefilter("ignore")
        return _benchmark(ledger, pcts, seed, asof)


def _benchmark(ledger, pcts, seed, asof) -> dict:
    if ledger is None:
        from engine.data.generator import generate
        ledger = generate()
    asof_ts = pd.Timestamp(asof)
    Xh, yh, cutoff = _ar_holdout(ledger, asof)
    yc = _daily_total(ledger["pos_sales"], asof)
    train_days, y_test = yc.index[:-HOLDOUT_DAYS], yc.iloc[-HOLDOUT_DAYS:]

    rows, recall = [], []
    for pct in pcts:
        D, truth = corrupt(ledger, pct, seed + int(pct))
        _, rs = run_checks(D)

        inv = D["invoices"]
        m0 = _ar_metrics(_ar_fit(inv, D["customers"], cutoff), Xh, yh)
        m1 = _ar_metrics(_ar_fit(inv, D["customers"], cutoff, rs["invoices"]), Xh, yh)
        rows += [{"corruption_pct": pct, "model": "ar_ontime_lr", "metric": k, "no_gating": round(m0[k], 4),
                  "with_gating": round(m1[k], 4)} for k in ("AUC", "Brier")]

        pos = D["pos_sales"][D["pos_sales"].date <= asof_ts]
        yd = pos.groupby("date").sales_usd.sum().reindex(train_days, fill_value=0.0)
        e0 = _pos_mape(yd, np.ones(len(yd)), y_test)
        e1 = _pos_mape(yd, _pos_day_weight(rs["pos_sales"], train_days), y_test)
        e2 = _pos_mape(_pos_imputed_total(pos, rs["pos_sales"], train_days), np.ones(len(train_days)), y_test)
        rows += [{"corruption_pct": pct, "model": "pos_sales", "metric": "MAPE", "no_gating": round(e0, 4),
                  "with_gating": round(e1, 4)},
                 {"corruption_pct": pct, "model": "pos_sales_impute_flagged", "metric": "MAPE",
                  "no_gating": round(e0, 4), "with_gating": round(e2, 4)}]

        if len(truth):
            r = _recall(truth, rs)
            recall += [{"corruption_pct": pct, "dataset": ds, "kind": kind, "n": int(len(g)),
                        "recall": round(float(g.caught.mean()), 4)} for (ds, kind), g in r.groupby(["dataset", "kind"])]
            recall += [{"corruption_pct": pct, "dataset": "all", "kind": "all", "n": int(len(r)),
                        "recall": round(float(r.caught.mean()), 4)}]
    return {"rows": rows, "recall": recall, "summary": _summary(rows, recall)}


def _summary(rows, recall) -> str:
    top = max(r["corruption_pct"] for r in rows)
    get = lambda model, metric: next(r for r in rows if r["corruption_pct"] == top and r["model"] == model
                                     and r["metric"] == metric)
    auc, mape, imp = get("ar_ontime_lr", "AUC"), get("pos_sales", "MAPE"), get("pos_sales_impute_flagged", "MAPE")
    rec = next((r["recall"] for r in recall if r["corruption_pct"] == top and r["dataset"] == "all"), None)
    s = (f"At {top}% injected errors, gating moves AR on-time AUC {auc['no_gating']:.3f} -> {auc['with_gating']:.3f}; "
         f"POS forecast MAPE is {mape['no_gating']:.1%} ungated, {mape['with_gating']:.1%} with dq weights and "
         f"{imp['with_gating']:.1%} when flagged store-days are imputed instead")
    return s + (f"; the checklist catches {rec:.0%} of corrupted records." if rec is not None else ".")


def load_cached(path: Path = OUT_PATH) -> dict | None:
    """What the pipeline should call: the last benchmark result, or None if it was never run."""
    return json.loads(path.read_text()) if path.exists() else None


if __name__ == "__main__":
    t = time.perf_counter()
    res = benchmark()
    secs = time.perf_counter() - t
    df = pd.DataFrame(res["rows"])
    df["delta"] = df.with_gating - df.no_gating
    print(df.to_string(index=False))
    rc = pd.DataFrame(res["recall"])
    if len(rc):
        print("\nDetection recall (share of injected errors flagged by >= 1 check):")
        print(rc.pivot_table(index=["dataset", "kind"], columns="corruption_pct", values="recall").to_string())
    print(f"\n{res['summary']}\n({secs:.1f}s)")
    OUT_PATH.parent.mkdir(exist_ok=True)
    OUT_PATH.write_text(json.dumps(res | {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                          "runtime_s": round(secs, 1)}, indent=1))
    print(f"wrote {OUT_PATH}")
