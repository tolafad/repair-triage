"""The Riverside Homes repairs policy as code (kb/riverside-homes-repairs-policy.md).

The model supplies facts (ReportFacts, PhotoFindings). This module alone decides
priority. Each issue is decided separately, by the first rule that matches, in
the order below; the case priority is the highest across issues (RHP-4).
"""
from datetime import datetime

from .models import Decision, Issue, IssueDecision, PhotoFindings, Priority, ReportFacts
from .phases import phase_for, to_uk

# RHP-8, RHP-9, RHP-10: hazards that are always an emergency.
EMERGENCY_HAZARDS = {
    "exposed_wiring": "RHP-9",
    "burning_smell_or_sparking": "RHP-9",
    "gas_smell": "RHP-9",
    "water_near_electrics": "RHP-8",
    "uncontrolled_water": "RHP-8",
    "sewage": "RHP-8",
    "cannot_secure_home": "RHP-10",
    "structural_movement": "RHP-10",
}

# RHP-14: outside this policy; refer, never invent a timescale.
REFERRALS = {
    "pests": "Pest control team",
    "fencing_garden": "Estates team",
    "communal": "Communal repairs team",
}

WINTER_MONTHS = {10, 11, 12, 1, 2, 3, 4}  # 1 October to 30 April (RHP-7)


def decide_priority(
    facts: ReportFacts,
    reported_at: datetime,
    vulnerabilities_on_record: list[str] | None = None,
    photo_findings: list[PhotoFindings] | None = None,
) -> Decision:
    if not facts.is_repair_report:
        # The pipeline must stop at the scope gate before reaching the rules.
        raise ValueError("decide_priority called for a report that is not a repair")

    photo_findings = photo_findings or []
    # RHP-5: vulnerability stated by the tenant OR held on the property record.
    vulnerable = bool(facts.vulnerabilities_stated or vulnerabilities_on_record)
    winter = to_uk(reported_at).month in WINTER_MONTHS
    phase = phase_for(reported_at)

    review_reasons: list[str] = []
    referral = None

    # RHP-11: photos can ADD hazards (raise priority) but are never used to lower it.
    photo_hazards = {h for p in photo_findings for h in p.hazards_seen}
    for p in photo_findings:
        if p.shows_less_than_described:
            review_reasons.append("Photo shows less than the tenant describes: contact the tenant "
                                  "before any downgrade (RHP-11)")
        elif not p.matches_description:
            # Covers both an unrelated photo and a photo where the described damage
            # isn't visible (E3: the model missed thin mould on a window seal). Either
            # way the photo is no evidence against the report, so the officer must
            # ask the tenant rather than downgrade.
            review_reasons.append("Photo does not show the problem described (unrelated photo, or the damage "
                                  "is not visible): contact the tenant before any downgrade (RHP-11)")
        if p.image_quality != "clear":
            review_reasons.append(f"Photo quality {p.image_quality}: priority set from the text (RHP-11)")

    decisions: list[IssueDecision] = []
    awaab = False
    temporary_heating = False
    for issue in facts.issues:
        hazards = set(issue.hazards) | photo_hazards
        priority, refs, in_awaab, reason = _decide_issue(issue, hazards, facts, vulnerable, winter, phase)
        if issue.category in REFERRALS:
            referral = REFERRALS[issue.category]
        if reason:
            review_reasons.append(reason)
        awaab = awaab or in_awaab
        # RHP-7: "otherwise P3, and we provide temporary heaters within 24 hours". Missing until
        # full run 2 (9 Nov): B1a's summary quoted it and the output check removed it, because
        # the rules had not produced it. The rules were incomplete, not the summary.
        if (winter and priority == Priority.P3 and "RHP-7" in refs
                and hazards & {"total_heating_loss", "total_hot_water_loss"}):
            temporary_heating = True
        decisions.append(IssueDecision(issue=issue, priority=priority, rule_refs=["RHP-4", *refs]))

    priorities = [d.priority for d in decisions if d.priority is not None]
    return Decision(
        priority=min(priorities) if priorities else None,   # RHP-4: highest wins
        issues=decisions,
        review_reasons=review_reasons,
        rule_refs=sorted({r for d in decisions for r in d.rule_refs}),
        awaabs_law_applies=awaab,
        referral=referral,
        temporary_heating=temporary_heating,
    )


def _decide_issue(issue: Issue, hazards: set[str], facts: ReportFacts,
                  vulnerable: bool, winter: bool, phase: int):
    """Returns (priority, rule refs, Awaab's Law applies, review reason or None).
    First matching rule wins; the numbers match the table in build-guide-day2.md."""

    # 1. Outside the repairs policy: referral, no priority, no timescale (RHP-14).
    if issue.category in REFERRALS:
        team = REFERRALS[issue.category]
        return None, ["RHP-14"], False, f"Outside the repairs policy: refer to {team} (RHP-14)"

    # 2. Emergency hazards (RHP-8, RHP-9, RHP-10). Always within Awaab's Law (all emergency hazards).
    emergency = sorted(h for h in hazards if h in EMERGENCY_HAZARDS)
    if emergency:
        return Priority.P1, sorted({EMERGENCY_HAZARDS[h] for h in emergency}), True, None

    # 3-6. Damp and mould (RHP-5, RHP-6). Significant damp and mould is Awaab's Law Phase 1.
    if issue.category == "damp_mould":
        refs = ["RHP-5", "RHP-6"]
        if vulnerable and facts.symptoms_stated:
            return Priority.P1, refs, True, None                       # 3
        if (issue.mould_extent == "over_1m2" or issue.recurring
                or (vulnerable and facts.vulnerable_person_sleeps_in_affected_room)):
            return Priority.P2, refs, True, None                       # 4
        if issue.mould_extent == "small_isolated":
            return Priority.P4, ["RHP-6"], False, None                 # 5
        # 6. Extent unknown: RHP-4 says use the higher priority when two could fit.
        return Priority.P2, refs, True, "Mould extent unknown: higher priority applied; confirm with tenant (RHP-4)"

    # 7-10. Heating and hot water (RHP-7). Excess cold joins Awaab's Law in Phase 2.
    if hazards & {"total_heating_loss", "total_hot_water_loss"}:
        if winter and vulnerable:
            return Priority.P1, ["RHP-5", "RHP-7"], True, None          # 7
        if winter and phase == 2:
            return Priority.P2, ["RHP-7"], True, None                  # 8
        return Priority.P3, ["RHP-7"], False, None                     # 9
    if "partial_heating_loss" in hazards:
        return Priority.P4, ["RHP-7"], False, None                     # 10

    # 11. Leaks (RHP-8). Leaks with a danger sign (near electrics, uncontrolled, sewage) were
    #     already made P1 by rule 2. Here: contained → P3; described as not contained → P1;
    #     containment unknown → P3 + a same-day call (D14a: probe L1–L3 on 8 Nov showed every
    #     plain "there's a leak" report has containment unknown, so P1 made each an emergency).
    if issue.category == "leak":
        if issue.contained is False:
            return Priority.P1, ["RHP-8"], True, None
        if issue.contained is None:
            return Priority.P3, ["RHP-8"], False, ("Leak containment unknown: call the tenant today to check whether "
                                                   "the water can be stopped or is near electrics; raise to P1 if so (RHP-8)")
        return Priority.P3, ["RHP-8"], False, None

    # 12. Other plumbing, e.g. a dripping tap (RHP-8).
    if issue.category == "plumbing_other":
        return Priority.P4, ["RHP-8"], False, None

    # 13. Anything else: routine, but a person should check the category.
    return Priority.P4, [], False, f"Issue '{issue.description or issue.category}' did not match a specific rule: check priority (RHP-4)"


def vulnerabilities_from_household(household: list[dict]) -> list[str]:
    """Vulnerabilities derivable from the property record's ages (RHP-5).
    Only age-based ones: anything else must be stated by the tenant."""
    found = set()
    for person in household:
        age = person.get("age")
        if age is None:
            continue
        if age < 5:
            found.add("under_5")
        if age >= 75:
            found.add("over_75")
    return sorted(found)
