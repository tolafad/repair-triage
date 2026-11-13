"""Working-day arithmetic and Awaab's Law phase selection.

Spec: RHP-3 (clock start), kb/README.md (GOV.UK timescales), docs/test-plan.md section C/D.
Every expected date here was computed before the code existed.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.rules.calendar import add_working_days, is_working_day
from app.rules.phases import phase_for

UK = ZoneInfo("Europe/London")


# ---------- bank holidays (loaded from data/bank-holidays.json, England and Wales) ----------
@pytest.mark.parametrize("d", [date(2026, 12, 25), date(2026, 12, 28), date(2027, 1, 1)])
def test_bank_holidays_are_not_working_days(d):
    assert not is_working_day(d)


@pytest.mark.parametrize("d", [date(2026, 12, 26), date(2026, 12, 27)])
def test_weekends_are_not_working_days(d):
    assert not is_working_day(d)


def test_ordinary_weekday_is_a_working_day():
    assert is_working_day(date(2026, 11, 9))


# ---------- add_working_days: day zero is the report date, day one the next working day ----------
@pytest.mark.parametrize("day_zero, n, expected", [
    (date(2026, 11, 9), 20, date(2026, 12, 7)),    # N1  P4 routine
    (date(2026, 11, 9), 10, date(2026, 11, 23)),   # N2  P2 investigate
    (date(2026, 11, 9), 5, date(2026, 11, 16)),    # E6  P3 urgent
    (date(2026, 11, 27), 5, date(2026, 12, 4)),    # B1a P3, Phase 1
    (date(2026, 12, 1), 10, date(2026, 12, 15)),   # B1b P2, Phase 2
    (date(2026, 12, 18), 10, date(2027, 1, 6)),    # B2  across Christmas and New Year
    (date(2026, 12, 12), 10, date(2026, 12, 29)),  # B3  reported on a Saturday
    (date(2026, 12, 24), 5, date(2027, 1, 5)),     # B4  Christmas Eve
])
def test_add_working_days(day_zero, n, expected):
    assert add_working_days(day_zero, n) == expected


def test_day_zero_is_never_counted():
    # Monday + 1 working day is Tuesday, not Monday.
    assert add_working_days(date(2026, 11, 9), 1) == date(2026, 11, 10)


# ---------- phase_for: Phase 2 from 30 Nov 2026 00:00 UK time ----------
def test_last_second_of_phase_1():
    assert phase_for(datetime(2026, 11, 29, 23, 59, 59, tzinfo=UK)) == 1


def test_first_second_of_phase_2():
    assert phase_for(datetime(2026, 11, 30, 0, 0, 0, tzinfo=UK)) == 2


def test_phase_uses_uk_time_not_utc():
    # 23:30 UTC on 29 Nov is still 29 Nov in London (GMT in winter), so Phase 1.
    assert phase_for(datetime(2026, 11, 29, 23, 30, tzinfo=ZoneInfo("UTC"))) == 1


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError):
        phase_for(datetime(2026, 11, 30, 9, 0))
