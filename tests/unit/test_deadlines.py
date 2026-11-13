"""Deadlines per priority. Spec: RHP-3, RHP-4, docs/test-plan.md."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.rules.deadlines import calculate_deadlines
from app.rules.models import Priority

UK = ZoneInfo("Europe/London")


def at(y, m, d, hh=10, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=UK)


def test_p1_is_24_clock_hours_including_bank_holidays():
    # B5: Saturday night on Boxing Day weekend.
    d = calculate_deadlines(Priority.P1, at(2026, 12, 26, 22, 0))
    assert d.make_safe_by == at(2026, 12, 27, 22, 0)


def test_p1_from_n3():
    d = calculate_deadlines(Priority.P1, at(2026, 11, 9))
    assert d.make_safe_by == at(2026, 11, 10)


def test_p2_investigate_by_and_follow_on_rules():
    d = calculate_deadlines(Priority.P2, at(2026, 11, 9))
    assert d.investigate_by == date(2026, 11, 23)
    # These depend on when the investigation ends, so they are rules, not dates.
    assert d.written_summary_rule == "within 3 working days of the investigation concluding"
    assert d.safety_work_rule == "within 5 working days of the investigation concluding"


def test_p2_friday_night_before_christmas():
    # B2: day zero is Fri 18 Dec even at 23:30.
    assert calculate_deadlines(Priority.P2, at(2026, 12, 18, 23, 30)).investigate_by == date(2027, 1, 6)


def test_p3_complete_by():
    assert calculate_deadlines(Priority.P3, at(2026, 11, 9)).complete_by == date(2026, 11, 16)


def test_p4_complete_by():
    assert calculate_deadlines(Priority.P4, at(2026, 11, 9)).complete_by == date(2026, 12, 7)


def test_p5_has_no_date():
    d = calculate_deadlines(Priority.P5, at(2026, 11, 9))
    assert d.make_safe_by is None and d.investigate_by is None and d.complete_by is None


def test_late_evening_utc_report_uses_uk_day_zero():
    # 23:30 UTC on Sun 8 Nov = 23:30 GMT on Sun 8 Nov (UK is on GMT): day zero Sunday,
    # day one Monday 9 Nov, so P3 = Fri 13 Nov.
    reported = datetime(2026, 11, 8, 23, 30, tzinfo=ZoneInfo("UTC"))
    assert calculate_deadlines(Priority.P3, reported).complete_by == date(2026, 11, 13)


def test_temporary_heaters_within_24_clock_hours():                # RHP-7, B1a
    d = calculate_deadlines(Priority.P3, at(2026, 11, 27, 10, 0), temporary_heating=True)
    assert d.complete_by == date(2026, 12, 4)
    assert d.temporary_heating_by == at(2026, 11, 28, 10, 0)
    assert calculate_deadlines(Priority.P3, at(2026, 11, 27, 10, 0)).temporary_heating_by is None
