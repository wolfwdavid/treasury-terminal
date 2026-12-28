"""Proposal store (out/proposals.json), human-in-the-loop approvals, simulated execution (out/sim_ledger.jsonl)."""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone

from agent import audit
from agent.policy import validate

_lock = threading.Lock()
STATE = {"killed": False}
EXECUTED = ("AUTO_EXECUTED_SIM", "EXECUTED_SIM")


class ApprovalError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _file():
    return audit.out_dir() / "proposals.json"


def load() -> dict[str, dict]:
    f = _file()
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _save(store: dict) -> None:
    _file().write_text(json.dumps(store, indent=1, default=str), encoding="utf-8")


def executed_today(store: dict, kind: str = "tbill_ladder") -> float:
    today = _now()[:10]
    return sum(p["params"].get("total", 0) for p in store.values()
               if p["kind"] == kind and p["status"] in EXECUTED and p.get("executed_at", "")[:10] == today)


def _execute(p: dict, actor: str) -> None:
    p["status"] = "AUTO_EXECUTED_SIM" if actor == "agent" else "EXECUTED_SIM"
    p["executed_at"] = _now()
    row = {"ts": p["executed_at"], "proposal_id": p["id"], "kind": p["kind"], "params": p["params"],
           "approvals": p["approvals"], "dry_run": True}
    with (audit.out_dir() / "sim_ledger.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")
    audit.append(actor, "execution", {"proposal_id": p["id"], "status": p["status"], "total": p["params"].get("total")})


def create(kind: str, params: dict, rationale: str, evidence_refs: list[str], snapshot: dict, policy: dict,
           run_id: str = "", created_by: str = "agent") -> dict:
    with _lock:
        store = load()
        p = {"id": "P-" + uuid.uuid4().hex[:8], "kind": kind, "params": params, "rationale": rationale,
             "evidence_refs": evidence_refs, "approvals": [], "created_by": created_by, "run_id": run_id,
             "created_at": _now()}
        res = validate(p, snapshot, policy, executed_today(store, kind), STATE["killed"])
        p.update(policy={"passed": res["passed"], "checks": res["checks"]}, status=res["status"],
                 approvals_required=res["approvals_required"])
        audit.append(created_by, "proposal", {k: p[k] for k in ("id", "kind", "params", "run_id")})
        audit.append("policy", "policy", {"proposal_id": p["id"], "status": p["status"], "checks": p["policy"]["checks"]})
        if p["status"] == "AUTO_EXECUTED_SIM":  # tiered autonomy: small, in-policy actions execute without a human
            _execute(p, "agent")
        store[p["id"]] = p
        _save(store)
        return p


def _get_pending(store: dict, pid: str, approver: str) -> dict:
    if STATE["killed"]:
        raise ApprovalError(423, "kill switch engaged: proposals are read-only")
    if pid not in store:
        raise ApprovalError(404, f"unknown proposal {pid}")
    if not approver or approver.strip().lower() == "agent":
        raise ApprovalError(403, "the agent cannot approve its own proposals")
    p = store[pid]
    if p["status"] != "PENDING_APPROVAL":
        raise ApprovalError(409, f"proposal is {p['status']}, not PENDING_APPROVAL")
    return p


def approve(pid: str, approver: str, auth: str = "unverified") -> dict:
    with _lock:
        store = load()
        p = _get_pending(store, pid, approver)
        if any(a["approver"] == approver for a in p["approvals"]):
            raise ApprovalError(409, f"{approver} already approved; a distinct approver is required")
        p["approvals"].append({"approver": approver, "ts": _now()})
        audit.append(approver, "approval", {"proposal_id": pid, "n": len(p["approvals"]), "required": p["approvals_required"],
                                           "auth": auth})
        if len(p["approvals"]) >= p["approvals_required"]:
            _execute(p, approver)
        _save(store)
        return p


def reject(pid: str, approver: str, auth: str = "unverified") -> dict:
    with _lock:
        store = load()
        p = _get_pending(store, pid, approver)
        p["status"] = "REJECTED"
        audit.append(approver, "approval", {"proposal_id": pid, "decision": "reject", "auth": auth})
        _save(store)
        return p


def kill() -> None:
    STATE["killed"] = True
    audit.append("user", "policy", {"kill_switch": True})


def reset() -> dict:
    """Demo reset: drop proposals + sim ledger, release the kill switch, archive the audit log and start a new chain."""
    with _lock:
        STATE["killed"] = False
        for f in (_file(), audit.out_dir() / "sim_ledger.jsonl"):
            f.unlink(missing_ok=True)
        archived = audit.archive()
        audit.append("user", "policy", {"demo_reset": True, "archived_audit": archived})
        return {"ok": True, "archived_audit": archived}
