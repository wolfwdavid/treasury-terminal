"""MongoDB Atlas persistence: system of record for the treasury agent.

Everything here is optional: no MONGODB_URI (or Atlas unreachable) -> functions return None/False
and the app keeps running on local files. Atlas failures never block a treasury action.

Collections (db `treasury_terminal`):
  snapshots        one doc per pipeline run (KPIs, forecast, ladder, alerts) -- history of every decision input
  ar_invoices      scored open receivables, upserted by invoice_id
  vendor_invoices  payables incl. paper-intake extractions + 3-way match result, upserted by invoice_no
  audit_log        mirror of the hash-chained agent audit trail (unique on chain+seq); re-verifiable in Atlas
  market_rates     time-series collection (SOFR, EFFR, T-bill CEYs, FX) per snapshot
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone

log = logging.getLogger("atlas")
DB_NAME = "treasury_terminal"
_lock = threading.Lock()
_client = None
_failed = False


def db():
    """Database handle, or None when Atlas is not configured/reachable (cached; retried after a failure only on restart)."""
    global _client, _failed
    if _failed:
        return None
    uri = os.getenv("MONGODB_URI")
    if not uri:
        try:
            from dotenv import load_dotenv
            load_dotenv()
            uri = os.getenv("MONGODB_URI")
        except ImportError:
            pass
    if not uri:
        return None
    with _lock:
        if _client is None:
            try:
                from pymongo import MongoClient
                c = MongoClient(uri, serverSelectionTimeoutMS=4000, appname="treasury-terminal")
                c.admin.command("ping")
                _client = c
                _ensure_schema(c[DB_NAME])
            except Exception as e:  # noqa: BLE001 -- Atlas is best-effort
                log.warning("Atlas unavailable: %s", e)
                _failed = True
                return None
    return _client[DB_NAME]


def _ensure_schema(d) -> None:
    from pymongo import ASCENDING
    if "market_rates" not in d.list_collection_names():
        d.create_collection("market_rates", timeseries={"timeField": "ts", "metaField": "series", "granularity": "hours"})
    d.audit_log.create_index([("chain", ASCENDING), ("seq", ASCENDING)], unique=True)
    d.ar_invoices.create_index("customer_id")
    d.vendor_invoices.create_index([("pay_date", ASCENDING)])


def status() -> dict:
    d = db()
    if d is None:
        return {"enabled": False, "reason": "no MONGODB_URI" if not os.getenv("MONGODB_URI") else "unreachable"}
    return {"enabled": True, "db": DB_NAME,
            "counts": {c: d[c].estimated_document_count() for c in
                       ("snapshots", "ar_invoices", "vendor_invoices", "audit_log", "market_rates")}}


# ------------------------------------------------------------------ writes
def sync_snapshot(snap: dict) -> bool:
    """Persist one pipeline run: snapshot summary, scored AR, payables, market time series."""
    d = db()
    if d is None:
        return False
    from pymongo import ReplaceOne, UpdateOne
    try:
        run_id = snap.get("version") or snap.get("generated_at")
        d.snapshots.replace_one({"_id": run_id}, {
            "_id": run_id, "asof": snap.get("asof"), "generated_at": snap.get("generated_at"),
            "kpis": snap.get("kpis"), "forecast": snap.get("forecast"), "ladder": snap.get("ladder"),
            "fx": snap.get("fx"), "alerts": snap.get("alerts"), "delta": snap.get("delta"),
            "sources": snap.get("sources")}, upsert=True)
        ops = [ReplaceOne({"_id": r["invoice_id"]}, {"_id": r["invoice_id"], **r, "run_id": run_id}, upsert=True)
               for r in snap.get("scores", [])]
        if ops:
            d.ar_invoices.bulk_write(ops, ordered=False)
        pay = (snap.get("payables") or {}).get("invoices", [])
        ops = [UpdateOne({"_id": r["invoice_no"]}, {"$set": {**r, "run_id": run_id}}, upsert=True) for r in pay]
        if ops:
            d.vendor_invoices.bulk_write(ops, ordered=False)
        m = snap.get("market") or {}
        ts = datetime.now(timezone.utc)
        pts = [{"ts": ts, "series": k, "value": float(v)} for k, v in (m.get("rates") or {}).items() if v is not None]
        pts += [{"ts": ts, "series": f"TBILL_{k}_CEY", "value": float(v["cey"])} for k, v in (m.get("tbills") or {}).items()
                if isinstance(v, dict) and v.get("cey") is not None]
        pts += [{"ts": ts, "series": k, "value": float(v)} for k, v in (m.get("fx_pairs") or {}).items() if v is not None]
        if pts:
            d.market_rates.insert_many(pts)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("Atlas sync_snapshot failed: %s", e)
        return False


def upsert_vendor_invoice(doc: dict) -> bool:
    """Paper-intake extraction (+ match result) lands here as soon as Gemma reads it."""
    d = db()
    if d is None or not doc.get("invoice_no"):
        return False
    try:
        d.vendor_invoices.update_one({"_id": doc["invoice_no"]}, {"$set": {**doc, "updated_at": datetime.now(timezone.utc)}},
                                     upsert=True)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("Atlas upsert_vendor_invoice failed: %s", e)
        return False


def mirror_audit(entry: dict, chain: str = "main") -> None:
    """Fire-and-forget mirror of one audit entry (never blocks the agent)."""
    def _w():
        d = db()
        if d is None:
            return
        try:
            d.audit_log.update_one({"chain": chain, "seq": entry["seq"]}, {"$setOnInsert": {**entry, "chain": chain}},
                                   upsert=True)
        except Exception as e:  # noqa: BLE001
            log.warning("Atlas mirror_audit failed: %s", e)
    threading.Thread(target=_w, daemon=True).start()


# ------------------------------------------------------------------ reads (computed inside Atlas)
def ar_aging() -> list[dict] | None:
    """AR aging buckets with $ and probability-weighted $ -- aggregation pipeline runs in Atlas."""
    d = db()
    if d is None:
        return None
    pipe = [
        {"$addFields": {"dpd": {"$multiply": [-1, {"$ifNull": ["$days_to_due", 0]}]}}},
        {"$bucket": {"groupBy": "$dpd", "boundaries": [-10_000, 1, 31, 61, 91, 10_000], "default": "other",
                     "output": {"n": {"$sum": 1}, "amount_usd": {"$sum": "$amount_usd"},
                                "expected_usd": {"$sum": {"$multiply": ["$amount_usd", {"$ifNull": ["$p_paid_30d", "$p_ens"]}]}},
                                "low_conf": {"$sum": {"$cond": ["$low_confidence", 1, 0]}}}}},
    ]
    labels = {-10_000: "current", 1: "1-30", 31: "31-60", 61: "61-90", 91: "90+"}
    return [{"bucket": labels.get(r["_id"], str(r["_id"])), **{k: r[k] for k in ("n", "amount_usd", "expected_usd", "low_conf")}}
            for r in d.ar_invoices.aggregate(pipe)]


def payment_run_totals() -> list[dict] | None:
    """Scheduled vendor cash-out per Tue/Thu run, held vs payable -- aggregated in Atlas."""
    d = db()
    if d is None:
        return None
    pipe = [{"$match": {"pay_date": {"$ne": None}}},
            {"$group": {"_id": "$pay_date", "n": {"$sum": 1}, "total_usd": {"$sum": {"$ifNull": ["$payable_usd", "$amount_usd"]}},
                        "held_usd": {"$sum": {"$cond": ["$hold", {"$ifNull": ["$amount_usd", 0]}, 0]}}}},
            {"$sort": {"_id": 1}}, {"$limit": 8}]
    return [{"pay_date": r["_id"], "n": r["n"], "total_usd": r["total_usd"], "held_usd": r["held_usd"]}
            for r in d.vendor_invoices.aggregate(pipe)]


def verify_audit_chain(chain: str = "main") -> dict | None:
    """Re-verify the hash chain from Atlas alone -- tamper evidence independent of the app server's disk."""
    d = db()
    if d is None:
        return None
    from agent.audit import _hash  # single source of truth for the chain hash
    prev, n = None, 0
    for e in d.audit_log.find({"chain": chain}, {"_id": 0, "chain": 0}).sort("seq", 1):
        body = {k: v for k, v in e.items() if k != "hash"}
        if prev is not None and body.get("prev_hash") != prev:
            return {"ok": False, "first_bad_seq": e["seq"], "n": n}
        if _hash(e) != e.get("hash"):
            return {"ok": False, "first_bad_seq": e["seq"], "n": n}
        prev, n = e["hash"], n + 1
    return {"ok": True, "n": n}

