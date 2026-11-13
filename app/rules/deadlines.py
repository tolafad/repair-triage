"""Response deadlines per priority (Riverside Homes RHP-3, RHP-4; Awaab's Law timescales).

P1 runs in clock hours; everything else in working days counted from day zero,
the UK date the report arrived.
"""
from datetime import datetime, timedelta

from .calendar import add_working_days
from .models import Deadlines, Priority
from .phases import to_uk

P2_WRITTEN_SUMMARY = "within 3 working days of the investigation concluding"
P2_SAFETY_WORK = "within 5 working days of the investigation concluding"


def calculate_deadlines(priority: Priority, reported_at: datetime, temporary_heating: bool = False) -> Deadlines:
    deadlines = _by_priority(priority, reported_at)
    if temporary_heating:
        # RHP-7: temporary heaters within 24 clock hours, whatever the overall priority.
        deadlines.temporary_heating_by = reported_at + timedelta(hours=24)
    return deadlines


def _by_priority(priority: Priority, reported_at: datetime) -> Deadlines:
    day_zero = to_uk(reported_at).date()

    if priority == Priority.P1:
        # 24 clock hours, including nights, weekends and bank holidays (RHP-3).
        return Deadlines(make_safe_by=reported_at + timedelta(hours=24))

    if priority == Priority.P2:
        # The investigation date is fixed now; the follow-on steps depend on when
        # the investigation actually ends, so they are shown as rules, not dates.
        return Deadlines(
            investigate_by=add_working_days(day_zero, 10),
            written_summary_rule=P2_WRITTEN_SUMMARY,
            safety_work_rule=P2_SAFETY_WORK,
        )

    if priority == Priority.P3:
        return Deadlines(complete_by=add_working_days(day_zero, 5))

    if priority == Priority.P4:
        return Deadlines(complete_by=add_working_days(day_zero, 20))

    # P5 planned works: no response date.
    return Deadlines()
