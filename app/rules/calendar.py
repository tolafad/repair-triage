"""Working-day arithmetic for England and Wales.

Working days exclude Saturdays, Sundays and bank holidays (RHP-3). Bank holidays
come from the official GOV.UK file saved at data/bank-holidays.json, so the
source of every holiday is traceable rather than hand-typed.
"""
import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

# app/rules/calendar.py -> parents[2] is the project root
BANK_HOLIDAYS_FILE = Path(__file__).resolve().parents[2] / "data" / "bank-holidays.json"


@lru_cache(maxsize=1)
def bank_holidays() -> frozenset[date]:
    """England and Wales bank holidays, read once and cached."""
    data = json.loads(BANK_HOLIDAYS_FILE.read_text(encoding="utf-8"))
    events = data["england-and-wales"]["events"]
    return frozenset(date.fromisoformat(e["date"]) for e in events)


def is_working_day(d: date) -> bool:
    """Monday to Friday, and not a bank holiday."""
    return d.weekday() < 5 and d not in bank_holidays()


def add_working_days(day_zero: date, n: int) -> date:
    """The date n working days after day_zero.

    Day zero (the day the report arrives) is never counted, even if it is a
    working day: day one is the next working day (Awaab's Law guidance, section 3).
    """
    if n < 0:
        raise ValueError("n must be zero or more")
    d = day_zero
    remaining = n
    while remaining > 0:
        d += timedelta(days=1)
        if is_working_day(d):
            remaining -= 1
    return d
