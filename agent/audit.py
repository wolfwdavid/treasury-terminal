"""Hash-chained, append-only audit log (out/audit.jsonl). hash = sha256(prev_hash + canonical_json(entry_without_hash))."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_lock = threading.Lock()
GENESIS = "0" * 64


def out_dir() -> Path:
    p = Path(os.getenv("TT_OUT_DIR", ROOT / "out"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def path() -> Path:
    return out_dir() / "audit.jsonl"


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _hash(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256((entry["prev_hash"] + _canon(body)).encode()).hexdigest()


def read() -> list[dict]:
    p = path()
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def append(actor: str, type_: str, payload) -> dict:
    with _lock:  # seq and prev_hash must be read and written atomically
        rows = read()
        last = rows[-1] if rows else None
        entry = {"seq": (last["seq"] + 1) if last else 0, "ts": datetime.now(timezone.utc).isoformat(),
                 "actor": actor, "type": type_, "payload": json.loads(_canon(payload)),
                 "prev_hash": last["hash"] if last else GENESIS}
        entry["hash"] = _hash(entry)
        with path().open("a", encoding="utf-8") as f:
            f.write(_canon(entry) + "\n")
    from engine.store import atlas  # chain id = hash of the chain's first entry (a reset starts a new chain)
    atlas.mirror_audit(entry, chain=rows[0]["hash"] if rows else entry["hash"])
    return entry


def archive() -> str | None:
    """Move audit.jsonl to audit-<ts>.jsonl so the next append starts a fresh chain at GENESIS. Returns the new name."""
    with _lock:
        if not path().exists():
            return None
        dest = out_dir() / f"audit-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.jsonl"
        path().rename(dest)
        return dest.name


def verify() -> tuple[bool, int | None]:
    prev = GENESIS
    for row in read():
        if row.get("prev_hash") != prev or _hash(row) != row.get("hash"):
            return False, row.get("seq")
        prev = row["hash"]
    return True, None
