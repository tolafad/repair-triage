"""Which Awaab's Law rule set applies to a report.

Phase 1 (from 27 Oct 2025): all emergency hazards + significant damp and mould.
Phase 2 (from 30 Nov 2026): adds excess cold and heat, falls, structural collapse,
fire and explosions, electrical hazards and domestic hygiene.
Source: GOV.UK Phase 1 and Phase 2 guidance for social landlords (kb/govuk/).

The phase is chosen by when the report arrives, in UK time (decision D12).
"""
from datetime import datetime
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
PHASE_2_STARTS = datetime(2026, 11, 30, 0, 0, tzinfo=UK)


def to_uk(dt: datetime) -> datetime:
    """Convert to UK time. Refuses naive datetimes: without a timezone, a report
    at 23:30 near the phase boundary or a day edge could land on the wrong day."""
    if dt.tzinfo is None:
        raise ValueError("reported_at must include a timezone")
    return dt.astimezone(UK)


def phase_for(reported_at: datetime) -> int:
    """1 or 2: the Awaab's Law phase in force when the report arrived."""
    return 2 if to_uk(reported_at) >= PHASE_2_STARTS else 1
