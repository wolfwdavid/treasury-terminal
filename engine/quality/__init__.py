"""Data-quality checklist: 8 dimensions, record-level dq_score, training/payment gating."""
from engine.quality.checks import CHECKS, DIMENSIONS, Check, record_ids
from engine.quality.score import gate, run_checks

__all__ = ["CHECKS", "DIMENSIONS", "Check", "gate", "record_ids", "run_checks"]
