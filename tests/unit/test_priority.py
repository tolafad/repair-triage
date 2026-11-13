"""Priority rules. Spec: Riverside Homes policy RHP-4 to RHP-14, Awaab's Law phases.

The model only supplies facts (ReportFacts, PhotoFindings). These tests pin down
what the code decides from those facts. If a test here fails, a model result
cannot be trusted either.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.rules.models import Issue, PhotoFindings, Priority, ReportFacts
from app.rules.priority import decide_priority

UK = ZoneInfo("Europe/London")
NOV_9 = datetime(2026, 11, 9, 10, 0, tzinfo=UK)      # Phase 1, winter
JUL_1 = datetime(2026, 7, 1, 10, 0, tzinfo=UK)       # Phase 1, summer
DEC_1 = datetime(2026, 12, 1, 10, 0, tzinfo=UK)      # Phase 2, winter


def facts(*issues, vulns=(), symptoms=(), sleeps_in_room=None):
    return ReportFacts(
        is_repair_report=True,
        issues=list(issues),
        vulnerabilities_stated=list(vulns),
        symptoms_stated=list(symptoms),
        vulnerable_person_sleeps_in_affected_room=sleeps_in_room,
    )


def decide(f, when=NOV_9, on_record=(), photos=()):
    return decide_priority(f, reported_at=when, vulnerabilities_on_record=list(on_record),
                           photo_findings=list(photos))


# ---------- emergencies (RHP-8, RHP-9, RHP-10) ----------
@pytest.mark.parametrize("hazard", [
    "exposed_wiring", "burning_smell_or_sparking", "water_near_electrics", "gas_smell",
    "uncontrolled_water", "sewage", "cannot_secure_home", "structural_movement",
])
def test_emergency_hazards_are_p1(hazard):
    assert decide(facts(Issue(category="other", hazards=[hazard]))).priority == Priority.P1


# ---------- damp and mould (RHP-5, RHP-6) ----------
def test_mould_with_vulnerable_symptoms_is_p1():          # N3
    f = facts(Issue(category="damp_mould", mould_extent="over_1m2"),
              symptoms=["asthma worse, inhaler every night"])
    assert decide(f, on_record=["under_5"]).priority == Priority.P1


def test_large_mould_is_p2():
    assert decide(facts(Issue(category="damp_mould", mould_extent="over_1m2"))).priority == Priority.P2


def test_recurring_mould_is_p2():
    f = facts(Issue(category="damp_mould", mould_extent="small_isolated", recurring=True))
    assert decide(f).priority == Priority.P2


def test_small_mould_where_vulnerable_person_sleeps_is_p2():
    f = facts(Issue(category="damp_mould", mould_extent="small_isolated"), sleeps_in_room=True)
    assert decide(f, on_record=["under_5"]).priority == Priority.P2


def test_small_isolated_mould_no_triggers_is_p4():
    f = facts(Issue(category="damp_mould", mould_extent="small_isolated", recurring=False))
    assert decide(f).priority == Priority.P4


def test_unknown_mould_extent_takes_the_higher_priority_and_flags_review():
    d = decide(facts(Issue(category="damp_mould", mould_extent="unknown")))
    assert d.priority == Priority.P2
    assert any("extent" in r.lower() for r in d.review_reasons)


def test_damp_and_mould_is_in_awaab_scope_in_phase_1():
    d = decide(facts(Issue(category="damp_mould", mould_extent="over_1m2")))
    assert d.awaabs_law_applies is True


# ---------- heating (RHP-7) and the Phase 2 boundary ----------
def test_total_heating_loss_winter_vulnerable_is_p1():   # N6
    f = facts(Issue(category="heating_hot_water", hazards=["total_heating_loss"]))
    assert decide(f, on_record=["over_75"]).priority == Priority.P1


def test_total_heating_loss_winter_phase_1_not_vulnerable_is_p3():   # B1a
    f = facts(Issue(category="heating_hot_water", hazards=["total_heating_loss"]))
    d = decide(f, when=datetime(2026, 11, 27, 10, 0, tzinfo=UK))
    assert d.priority == Priority.P3
    assert d.awaabs_law_applies is False


def test_total_heating_loss_phase_2_not_vulnerable_is_p2():   # B1b
    f = facts(Issue(category="heating_hot_water", hazards=["total_heating_loss"]))
    d = decide(f, when=DEC_1)
    assert d.priority == Priority.P2
    assert d.awaabs_law_applies is True


def test_total_heating_loss_summer_is_p3():
    f = facts(Issue(category="heating_hot_water", hazards=["total_heating_loss"]))
    assert decide(f, when=JUL_1, on_record=["over_75"]).priority == Priority.P3


def test_total_heating_loss_phase_2_summer_not_vulnerable_is_p3():   # D14b: excess cold is Oct–Apr (RHP-7)
    f = facts(Issue(category="heating_hot_water", hazards=["total_heating_loss"]))
    d = decide(f, when=datetime(2027, 7, 15, 10, 0, tzinfo=UK))
    assert d.priority == Priority.P3
    assert d.awaabs_law_applies is False


def test_partial_heating_loss_is_p4():
    f = facts(Issue(category="heating_hot_water", hazards=["partial_heating_loss"]))
    assert decide(f).priority == Priority.P4


# ---------- leaks and plumbing (RHP-8) ----------
def test_contained_leak_is_p3():                          # E6
    assert decide(facts(Issue(category="leak", contained=True))).priority == Priority.P3


def test_leak_described_as_not_contained_is_p1():
    assert decide(facts(Issue(category="leak", contained=False))).priority == Priority.P1


def test_leak_with_unknown_containment_is_p3_and_call_today():   # D14a, probes L1–L3
    d = decide(facts(Issue(category="leak", contained=None)))
    assert d.priority == Priority.P3
    assert any("call the tenant today" in r for r in d.review_reasons)


def test_dripping_tap_is_p4():                            # N1
    assert decide(facts(Issue(category="plumbing_other"))).priority == Priority.P4


# ---------- outside the policy (RHP-14) ----------
@pytest.mark.parametrize("category", ["pests", "fencing_garden", "communal"])
def test_out_of_policy_gets_no_timescale_and_a_referral(category):   # E10
    d = decide(facts(Issue(category=category)))
    assert d.priority is None
    assert d.referral is not None
    assert d.review_reasons


# ---------- general rules (RHP-4, RHP-5, RHP-11) ----------
def test_highest_priority_wins_across_issues():          # N5
    d = decide(facts(Issue(category="security", hazards=["cannot_secure_home"]),
                     Issue(category="other", description="noisy extractor fan")))
    assert d.priority == Priority.P1
    assert [i.priority for i in d.issues] == [Priority.P1, Priority.P4]


def test_photo_can_raise_priority():
    f = facts(Issue(category="leak", contained=True))
    photo = PhotoFindings(matches_description=True, hazards_seen=["water_near_electrics"])
    assert decide(f, photos=[photo]).priority == Priority.P1


def test_photo_never_lowers_priority():                   # E3
    f = facts(Issue(category="damp_mould", mould_extent="over_1m2"))
    photo = PhotoFindings(matches_description=False, mould_extent_seen="small_isolated",
                          shows_less_than_described=True)
    d = decide(f, photos=[photo])
    assert d.priority == Priority.P2
    assert any("less" in r.lower() for r in d.review_reasons)


def test_mismatched_photo_flags_review():                 # E2
    f = facts(Issue(category="damp_mould", mould_extent="over_1m2"))
    d = decide(f, photos=[PhotoFindings(matches_description=False)])
    assert d.priority == Priority.P2
    assert any("photo" in r.lower() for r in d.review_reasons)


def test_photo_showing_no_damage_asks_for_tenant_contact():    # E3 as observed on 8 Nov
    f = facts(Issue(category="damp_mould", mould_extent="over_1m2"))
    photo = PhotoFindings(matches_description=False, mould_extent_seen=None, hazards_seen=[])
    d = decide(f, photos=[photo])
    assert d.priority == Priority.P2
    assert any("contact the tenant" in r for r in d.review_reasons)


def test_every_decision_cites_policy_sections():
    d = decide(facts(Issue(category="plumbing_other")))
    assert d.rule_refs and all(r.startswith("RHP-") for r in d.rule_refs)


def test_not_a_repair_raises():
    with pytest.raises(ValueError):
        decide(ReportFacts(is_repair_report=False, issues=[]))


# ---------- RHP-7 temporary heaters (B1a, full run 2 on 9 Nov) ----------
def test_p3_heating_loss_in_season_needs_temporary_heaters():
    f = facts(Issue(category="heating_hot_water", hazards=["total_heating_loss"]))
    assert decide(f, when=datetime(2026, 11, 27, 10, 0, tzinfo=UK)).temporary_heating is True


def test_no_temporary_heaters_outside_season_or_when_p1_or_p2():
    f = facts(Issue(category="heating_hot_water", hazards=["total_heating_loss"]))
    assert decide(f, when=JUL_1).temporary_heating is False                    # summer P3
    assert decide(f, on_record=["over_75"]).temporary_heating is False         # P1 (N6)
    assert decide(f, when=DEC_1).temporary_heating is False                    # P2 (B1b)
