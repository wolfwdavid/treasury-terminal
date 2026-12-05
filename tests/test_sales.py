"""POS sales forecast + store trend detection on a synthetic 2-year, 6-store fixture."""
import numpy as np
import pandas as pd
import pytest

from engine.contracts import ASOF, HORIZON_WEEKS
from engine.forecast.sales import detect_sales_trends, forecast_pos, holiday_dates, settle
from engine.forecast.twcf import week_edges

DOW_MULT = np.array([0.8, 0.75, 0.85, 0.95, 1.25, 1.5, 0.9])
SLIP_STORE = "S6"


def make_pos(slip: bool = True) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    asof = pd.Timestamp(ASOF)
    dates = pd.date_range(asof - pd.Timedelta(days=2 * 364 + 13), asof)
    lift = np.ones(len(dates))
    for y in range(dates[0].year, dates[-1].year + 1):
        for h, d in holiday_dates(y).items():
            for k in (1, 2, 3):
                lift[dates == d - pd.Timedelta(days=k)] *= 1.6 if h in ("thanksgiving", "christmas") else 1.3
            if h == "christmas":
                lift[dates == d] = 0.0                    # stores closed
    season = 1 + 0.1 * np.cos(2 * np.pi * (dates.dayofyear - 180) / 365.25)
    trend = 1.04 ** ((dates - dates[0]).days / 365.25)
    rows = []
    for i in range(6):
        sid = f"S{i + 1}"
        level = 9000 * (1 + 0.15 * i) * DOW_MULT[dates.weekday] * lift * season * trend
        if slip and sid == SLIP_STORE:
            level = level * np.where(dates > asof - pd.Timedelta(days=56), 0.75, 1.0)
        sales = level * rng.lognormal(0, 0.06, len(dates))
        lag = rng.choice([1, 2], len(dates), p=[0.7, 0.3])
        settle_d = np.busday_offset(dates.values.astype("datetime64[D]"), lag, roll="forward")
        rows.append(pd.DataFrame({"date": dates, "store_id": sid, "store_name": f"Store {i + 1}",
                                  "sales_usd": sales, "card_share": 0.8,
                                  "settle_date": pd.to_datetime(settle_d)}))
    return pd.concat(rows, ignore_index=True)


@pytest.fixture(scope="module")
def pos():
    return make_pos()


@pytest.fixture(scope="module")
def fc(pos):
    return forecast_pos(pos, ASOF, n_paths=500)


def test_holiday_dates():
    h = holiday_dates(2026)
    assert h["thanksgiving"] == pd.Timestamp("2026-11-26") and h["easter"] == pd.Timestamp("2026-04-05")
    assert h["memorial"] == pd.Timestamp("2026-05-25") and h["labor"] == pd.Timestamp("2026-09-07")


def test_settle_conserves_and_skips_weekends():
    start = pd.Timestamp("2026-12-04")                    # Fri
    r = settle(np.array([100.0, 100.0, 100.0]), start, 0.8, np.array([0.0, 1.0]))   # card T+1
    assert r.sum() == pytest.approx(300)
    assert r[:3] == pytest.approx([20, 20, 20])           # cash same day, incl. weekend
    assert r[3] == pytest.approx(80)                      # Fri card T+1 -> Mon
    assert r[4] == pytest.approx(160)                     # Sat/Sun card: first business day is Mon, T+1 -> Tue


def test_shapes_and_week_alignment(fc):
    _, starts = week_edges(ASOF)
    assert len(fc["daily"]) == 91 and fc["daily"][0]["date"] == "2026-12-05"
    assert [w["week_start"] for w in fc["weekly"]] == [s.date().isoformat() for s in starts]
    assert fc["paths_weekly"].shape == (500, HORIZON_WEEKS)
    for w in fc["weekly"]:
        assert 0 < w["receipts_p5"] <= w["receipts_p50"] <= w["receipts_p95"]
    for d in fc["daily"]:
        assert d["p5"] <= d["p50"] <= d["p95"]


def test_components_recover_truth(fc):
    c = fc["components"]
    assert c["dow_factors"]["Sat"] > c["dow_factors"]["Fri"] > c["dow_factors"]["Mon"]
    assert c["dow_factors"]["Sat"] / c["dow_factors"]["Tue"] == pytest.approx(1.5 / 0.75, rel=0.05)
    assert c["holiday_lift"]["christmas"] == pytest.approx(0.6, abs=0.1)
    assert 0.0 < c["trend_pct_yoy"] < 0.08
    assert c["card_share"] == pytest.approx(0.8)
    assert c["card_lag_pmf"][1] == pytest.approx(0.7, abs=0.05)


def test_model_beats_seasonal_naive():
    # no structural break in the holdout: a store slump there is unforecastable by either model
    fc = forecast_pos(make_pos(slip=False), ASOF, n_paths=50)
    assert fc["mape_backtest"] < fc["mape_baseline"]
    assert fc["mape_backtest"] < 0.05


def test_weekly_receipts_match_sales_scale(fc, pos):
    # a mid-horizon week (no holidays, settlement fully inside): receipts ~ 7 days of sales
    wk5 = fc["weekly"][4]
    days = [d for d in fc["daily"] if wk5["week_start"] <= d["date"] < (pd.Timestamp(wk5["week_start"]) + pd.Timedelta(days=7)).date().isoformat()]
    assert wk5["receipts_p50"] == pytest.approx(sum(d["p50"] for d in days), rel=0.08)


def test_detect_slipping_store(pos):
    res = detect_sales_trends(pos, ASOF)
    assert len(res) == 6
    flagged = {r["store_id"] for r in res if r["slipping"]}
    assert flagged == {SLIP_STORE}
    s6 = next(r for r in res if r["store_id"] == SLIP_STORE)
    assert s6["yoy_pct"] == pytest.approx(0.75 * 1.04 - 1, abs=0.04)
    assert res[0]["store_id"] == SLIP_STORE              # worst first
