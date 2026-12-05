"""M4 alerts and since-last-run delta. Both operate on snapshot dicts (contracts.Snapshot)."""
from __future__ import annotations

import pandas as pd

FLASH_DAYS = 14
BIG_INVOICE_USD, LOW_P = 250_000, 0.5
INVESTABLE_USD = 500_000
FX_MOVE = 0.01
P_MOVE = 0.05      # customer P(on-time) move that earns a card
ALARM_SLIP = 0.01  # already-alarmed customer still slipping
MAX_CUSTOMER_CARDS = 4
KPI_MOVE = 0.05   # relative change that earns a delta card
# +1: higher is better, -1: higher is worse
KPI_DIR = {"operating_cash": 1, "idle_cash": 1, "investable": 1, "cash_at_risk": 1, "coverage_weeks": 1,
           "blended_yield": 1, "dso": -1, "bpdso": -1, "add": -1, "low_conf_ar_share": -1, "fx_var95": -1}
PAIR_CCY = {"EURUSD": ("EUR", 1), "GBPUSD": ("GBP", 1), "USDJPY": ("JPY", -1)}   # sign: pair up = ccy up?


def _m(x: float) -> str:
    return f"{'-' if x < 0 else ''}${abs(x) / 1e6:.2f}M"


def _pct(p: float | None) -> str | None:
    return None if p is None else f"{p:.0%}"


def _fx_moves(prev: dict | None, cur: dict) -> list[dict]:
    """Pairs that moved > FX_MOVE; impact = net exposure x ccy move (negative = loss)."""
    if not prev:
        return []
    p, c = prev.get("market", {}).get("fx_pairs", {}), cur.get("market", {}).get("fx_pairs", {})
    net = {e["ccy"]: e.get("net_usd", 0.0) for e in cur.get("fx", {}).get("exposure", [])}
    out = []
    for pair, (ccy, sign) in PAIR_CCY.items():
        if p.get(pair) and c.get(pair) and abs(c[pair] / p[pair] - 1) > FX_MOVE:
            move = c[pair] / p[pair] - 1
            out.append({"pair": pair, "from": p[pair], "to": c[pair], "move": move,
                        "impact_usd": net.get(ccy, 0.0) * sign * move})
    return out


def tier_alerts(snap: dict, prev: dict | None = None) -> list[dict]:
    alerts = []
    fc = snap.get("forecast", {})
    buffer = fc.get("buffer", snap.get("kpis", {}).get("buffer"))
    horizon = pd.Timestamp(snap["asof"]) + pd.Timedelta(days=FLASH_DAYS)
    for i, w in enumerate(fc.get("weeks", [])):
        if buffer is not None and pd.Timestamp(w["week_start"]) <= horizon and w["p5"] < buffer:
            alerts.append({"tier": "FLASH", "code": "BUFFER_P5",
                           "title": f"P5 cash below buffer in week {w.get('week', i + 1)}",
                           "detail": f"Week of {w['week_start']}: P5 {_m(w['p5'])} vs buffer {_m(buffer)}",
                           "evidence": f"forecast.weeks[{i}].p5"})
            break
    for i, s in enumerate(snap.get("scores", [])):
        if s["amount_usd"] >= BIG_INVOICE_USD and s["p_ens"] < LOW_P:
            alerts.append({"tier": "PRIORITY", "code": "BIG_INVOICE_RISK",
                           "title": f"{s.get('customer_name', s['customer_id'])} {s['invoice_id']} at risk",
                           "detail": f"{_m(s['amount_usd'])}, " + (f"{-s['days_to_due']} days overdue, payer score {s['p_ens']:.2f}" if s.get("is_overdue")
                                                       else f"P(on-time) {s['p_ens']:.2f}"),
                           "evidence": f"scores[{i}]"})
    for i, c in enumerate(snap.get("trends", {}).get("customers", [])):
        if c["status"] == "alarm":
            lead = f", {c['lead_invoices']} invoices before on-time rate fell below 50%" if (c.get("lead_invoices") or 0) > 0 else ""
            alerts.append({"tier": "PRIORITY", "code": "CUSUM",
                           "title": f"{c['name']} payment drift",
                           "detail": f"CUSUM alarm at invoice #{c['alarm_idx'] + 1}, slope {c['slope']:+.1f} days/invoice{lead}",
                           "evidence": f"trends.customers[{i}]"})
    inv = snap.get("kpis", {}).get("investable", 0.0)
    if inv >= INVESTABLE_USD:
        alerts.append({"tier": "ROUTINE", "code": "INVESTABLE", "title": "Investable cash available",
                       "detail": f"{_m(inv)} can go into a T-bill ladder inside the buffer", "evidence": "kpis.investable"})
    for f in _fx_moves(prev, snap):
        alerts.append({"tier": "ROUTINE", "code": "FX_MOVE", "title": f"{f['pair']} moved {f['move']:+.1%}",
                       "detail": f"{f['from']:.4f} -> {f['to']:.4f}, exposure impact {f['impact_usd']:+,.0f} USD",
                       "evidence": f"market.fx_pairs.{f['pair']}"})
    return alerts


def _cust_p(snap: dict) -> dict[str, tuple[str, float, float]]:
    """customer_id -> (name, open-$-weighted mean p_ens, open $)."""
    df = pd.DataFrame(snap.get("scores", []))
    if df.empty:
        return {}
    df = df.assign(name=df.get("customer_name", df.customer_id), wp=df.p_ens * df.amount_usd)
    g = df.groupby("customer_id").agg(name=("name", "first"), wp=("wp", "sum"), usd=("amount_usd", "sum"))
    return {cid: (r["name"], r["wp"] / r["usd"] if r["usd"] else 0.0, r["usd"]) for cid, r in g.iterrows()}


def _customer_cards(prev: dict, cur: dict) -> list[dict]:
    """Customer-level moves: P(on-time) shift >= P_MOVE, or a CUSUM status change into alarm / improving.
    A customer already in alarm that keeps slipping (>= ALARM_SLIP) is reported with its real (small) move."""
    p0, p1 = _cust_p(prev), _cust_p(cur)
    st0 = {c["customer_id"]: c["status"] for c in prev.get("trends", {}).get("customers", [])}
    st1 = {c["customer_id"]: (c["name"], c["status"]) for c in cur.get("trends", {}).get("customers", [])}
    out = []
    for cid in p1.keys() | st1.keys():
        name, p, usd = p1[cid] if cid in p1 else (st1[cid][0], None, 0.0)
        a = p0[cid][1] if cid in p0 else None
        d = None if a is None or p is None else p - a
        s0, s1 = st0.get(cid), st1.get(cid, (None, None))[1]
        if s1 != s0 and s1 in ("alarm", "improving"):
            tag, sev = ("ESCALATED" if s1 == "alarm" else "IMPROVED"), 2
        elif s0 == s1 == "alarm" and d is not None and d <= -ALARM_SLIP:
            tag, sev = "ESCALATED", 2
        elif d is not None and abs(d) >= P_MOVE:
            tag, sev = ("IMPROVED" if d > 0 else "ESCALATED"), 2 if abs(d) >= 0.25 else 1
        else:
            continue
        out.append({"kind": "customer", "subject": name, "from": _pct(a), "to": _pct(p), "tag": tag, "severity": sev,
                    "exposure_usd": usd, "p_now": p, "detail": f"CUSUM {s0 or 'n/a'} -> {s1 or 'n/a'}, {_m(usd)} open"})
    # riskiest first: severity, then lowest current P(on-time), then open $
    return sorted(out, key=lambda c: (-c["severity"], 1.0 if c["p_now"] is None else c["p_now"],
                                      -c["exposure_usd"], c["subject"]))[:MAX_CUSTOMER_CARDS]


def diff(prev: dict | None, cur: dict) -> list[dict]:
    if not prev:
        return []
    out = []
    k0, k1 = prev.get("kpis", {}), cur.get("kpis", {})
    for k, sign in KPI_DIR.items():
        a, b = k0.get(k), k1.get(k)
        if a and b is not None and abs(b / a - 1) > KPI_MOVE:
            out.append({"kind": "kpi", "subject": k, "from": a, "to": b,
                        "tag": "IMPROVED" if (b - a) * sign > 0 else "ESCALATED", "severity": 1})
    for f in _fx_moves(prev, cur):
        out.append({"kind": "fx", "subject": f["pair"], "from": f["from"], "to": f["to"],
                    "tag": "IMPROVED" if f["impact_usd"] >= 0 else "ESCALATED", "severity": 1})
    return _customer_cards(prev, cur) + sorted(out, key=lambda d: -d["severity"])   # customer cards lead
