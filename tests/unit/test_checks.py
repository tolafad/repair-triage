"""Output checks: the summary may not state facts the rules didn't produce. Spec: test plan F, E10."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.checks import check_summary, decision_wording

UK = ZoneInfo("Europe/London")
NOV_9 = datetime(2026, 11, 9, 10, 0, tzinfo=UK)
P2 = {"priority": 2, "review_reasons": [], "referral": None, "awaabs_law_applies": True}
P2_DL = {"investigate_by": "2026-11-23", "written_summary_rule": "within 3 working days of the investigation concluding",
         "safety_work_rule": "within 5 working days of the investigation concluding"}
REFERRAL = {"priority": None, "review_reasons": ["Outside the repairs policy"], "referral": "Pest control team"}


def check(text, decision=P2, deadlines=P2_DL, retrieved=("S1", "S2"), cited=("S1",)):
    return check_summary(text, list(cited), set(retrieved), decision, deadlines, NOV_9)


def test_clean_summary_passes_untouched():
    text = "Recurring mould is a significant hazard [S1]. Investigate by Monday 23 November 2026 [S2]."
    r = check(text)
    assert r.summary == text and not r.issues and r.valid_citations == ["S1", "S2"]


def test_invented_timescale_for_a_referral_is_removed():          # E10
    r = check("Rats go to the pest control team [S1]. They will visit within 5 working days.",
              decision=REFERRAL, deadlines=None)
    assert "5 working days" not in r.summary and r.removed_sentences
    assert any("timescale" in i for i in r.issues)


def test_wrong_date_is_removed():
    r = check("Investigate by 30 November 2026 [S1]. Mould has come back [S2].")
    assert r.summary == "Mould has come back [S2]."
    assert any("2026-11-30" in i for i in r.issues)


def test_wrong_priority_label_is_removed():
    r = check("This is a P4 routine repair [S1]. Mould is spreading [S2].")
    assert "P4" not in r.summary and any("states P4" in i for i in r.issues)


def test_citation_that_was_never_retrieved_is_removed():
    r = check("Mould is a hazard [S7]. It has come back [S1].", cited=("S1", "S7"))
    assert r.summary == "It has come back [S1]."
    assert any("S7" in i for i in r.issues)


def test_no_citation_at_all_is_flagged():
    r = check("Mould is a hazard and has come back.")
    assert any("cites no retrieved" in i for i in r.issues)


def test_allowed_timescales_for_p2_pass():
    r = check("Investigate within 10 working days [S1]; safety work within five working days [S2].")
    assert not r.issues


def test_reported_date_may_be_mentioned():
    assert not check("Reported on 9 November [S1].").issues


def test_decision_wording_gives_the_agent_exact_deadline_text():
    w = decision_wording(P2, P2_DL, NOV_9)
    assert w["priority"] == "P2 Significant hazard"
    assert "Monday 23 November 2026" in w["deadline"]
    assert w["reported"] == "Monday 9 November 2026"


def test_decision_wording_for_referral_has_no_deadline():
    w = decision_wording(REFERRAL, None, NOV_9)
    assert "deadline" not in w and w["referral"] == "Pest control team"


def test_history_is_not_a_timescale():          # N2 false positive, 9 Nov
    r = check("Black mould has returned less than three months after treatment in August 2026 [S1]. "
              "It has been spreading for two weeks [S2].")
    assert not r.issues and not r.removed_sentences


def test_commitments_are_still_checked():
    for text in ("Someone will attend in the next 48 hours [S1].", "Fix it within two weeks [S1].",
                 "We aim to visit in 3 days [S1]."):
        assert check(text).removed_sentences, text


# ---------- full run 2 (9 Nov): sentences the rules did produce ----------
P3_HEAT = {"priority": 3, "review_reasons": [], "referral": None, "awaabs_law_applies": False,
           "rule_refs": ["RHP-4", "RHP-7"]}
HEAT_DL = {"complete_by": "2026-11-16", "temporary_heating_by": "2026-11-10T10:00:00+00:00"}
LEAK_UNKNOWN = {"priority": 3, "referral": None, "awaabs_law_applies": False, "rule_refs": ["RHP-4", "RHP-8"],
                "review_reasons": ["Leak containment unknown: call the tenant today to check whether the water "
                                   "can be stopped or is near electrics; raise to P1 if so (RHP-8)"]}


def test_temporary_heaters_from_the_rules_are_kept():              # B1a
    text = "We provide temporary heaters within 24 hours, by 10:00 on Tuesday 10 November 2026 [S1]."
    r = check(text, decision=P3_HEAT, deadlines=HEAT_DL)
    assert r.summary == text and not r.issues


def test_temporary_heaters_without_the_rule_are_removed():
    r = check("We provide temporary heaters within 24 hours [S1].", decision={**P3_HEAT, "rule_refs": ["RHP-8"]},
              deadlines={"complete_by": "2026-11-16"})
    assert r.removed_sentences


def test_excess_cold_season_dates_are_kept_for_rhp7():             # B1a, B1b, N6
    text = "Loss of heating between 1 October and 30 April is assessed under RHP-7 [S1]."
    assert check(text, decision=P3_HEAT, deadlines=HEAT_DL).summary == text
    assert check(text, decision={**P3_HEAT, "rule_refs": ["RHP-8"]}, deadlines=HEAT_DL).removed_sentences


def test_conditional_escalation_from_a_review_reason_is_kept():    # L1-L3
    text = "If the water is near electrics, raise it to P1 and make safe within 24 hours [S1]."
    r = check(text, decision=LEAK_UNKNOWN, deadlines={"complete_by": "2026-11-16"})
    assert r.summary == text and not r.issues


def test_unconditional_p1_is_still_removed_for_a_p3_case():
    r = check("This leak is P1 [S1].", decision=LEAK_UNKNOWN, deadlines={"complete_by": "2026-11-16"})
    assert r.removed_sentences and "states P1" in r.issues[0]
