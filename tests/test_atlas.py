"""Atlas layer: disabled without a URI, and the chain verifier agrees with agent/audit.py hashing."""
import copy

from agent import audit
from engine.store import atlas


class _Cursor(list):
    def sort(self, key, direction):
        return _Cursor(sorted(self, key=lambda e: e[key], reverse=direction < 0))


class _Coll:
    def __init__(self, docs):
        self.docs = docs

    def find(self, flt, proj):
        return _Cursor({k: v for k, v in d.items() if k not in proj} for d in self.docs if d["chain"] == flt["chain"])


class _DB:
    def __init__(self, docs):
        self.audit_log = _Coll(docs)


def test_disabled_without_uri(monkeypatch):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    monkeypatch.setattr(atlas, "_client", None)
    monkeypatch.setattr(atlas, "_failed", False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    assert atlas.db() is None
    assert atlas.status()["enabled"] is False
    assert atlas.sync_snapshot({"scores": []}) is False
    assert atlas.ar_aging() is None


def test_verify_chain_matches_local_hashing(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "path", lambda: tmp_path / "audit.jsonl")
    monkeypatch.setattr(atlas, "mirror_audit", lambda *a, **k: None)
    rows = [audit.append("agent", "prompt", {"msg": f"m{i}"}) for i in range(4)]
    docs = [{**r, "chain": "c1", "_id": i} for i, r in enumerate(rows)]
    monkeypatch.setattr(atlas, "db", lambda: _DB(docs))
    assert atlas.verify_audit_chain("c1") == {"ok": True, "n": 4}

    tampered = copy.deepcopy(docs)
    tampered[2]["payload"]["msg"] = "edited"
    monkeypatch.setattr(atlas, "db", lambda: _DB(tampered))
    assert atlas.verify_audit_chain("c1") == {"ok": False, "first_bad_seq": 2, "n": 2}
