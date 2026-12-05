"""Payment-run calendar: vendor cash goes out only on Tue/Thu bank business days, never after the due date."""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

WEEKDAYS = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}

# Federal Reserve bank holidays. Sunday holidays are observed Monday; Saturday holidays are not observed (Fed is open Friday).
FED_HOLIDAYS = frozenset(date.fromisoformat(d) for d in [
    "2025-01-01", "2025-01-20", "2025-02-17", "2025-05-26", "2025-06-19", "2025-07-04",
    "2025-09-01", "2025-10-13", "2025-11-11", "2025-11-27", "2025-12-25",
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-05-25", "2026-06-19",
    "2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-05-31", "2027-07-05",
    "2027-09-06", "2027-10-11", "2027-11-11", "2027-11-25",
])


def _d(x) -> date:
    return pd.Timestamp(x).date()


def is_run_day(d, run_days=("Tue", "Thu"), holidays=FED_HOLIDAYS) -> bool:
    d = _d(d)
    return d.weekday() in {WEEKDAYS[r] for r in run_days} and d not in holidays


def payment_date(due_date, run_days=("Tue", "Thu"), holidays=FED_HOLIDAYS, policy="on_or_before") -> date:
    """Latest run day on or before due_date (never pay late)."""
    if policy != "on_or_before":
        raise ValueError(f"unsupported policy {policy!r}")
    d = _d(due_date)
    while not is_run_day(d, run_days, holidays):
        d -= timedelta(days=1)
    return d


def next_run_dates(asof, n: int, run_days=("Tue", "Thu"), holidays=FED_HOLIDAYS) -> list[date]:
    """The next n run days strictly after asof (asof is an end-of-day snapshot)."""
    d, out = _d(asof), []
    while len(out) < n:
        d += timedelta(days=1)
        if is_run_day(d, run_days, holidays):
            out.append(d)
    return out
