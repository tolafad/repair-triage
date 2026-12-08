"""Shared data shapes.

Two kinds of model live here:
- Filled by the AI (ReportFacts, Issue, PhotoFindings). Every field has a
  description, because these classes become the JSON schema the model fills in,
  and the descriptions are its instructions for each field.
- Produced by our code (IssueDecision, Decision, Deadlines). The AI never sets these.
"""
from datetime import date, datetime
from enum import IntEnum
from typing import Literal, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Part 1: vocabularies shared by everything
# ---------------------------------------------------------------------------
class Priority(IntEnum):
    """Lower number = more urgent, so min() gives the highest priority."""
    P1 = 1  # Emergency: make safe within 24 hours
    P2 = 2  # Significant hazard (Awaab's Law): investigate within 10 working days
    P3 = 3  # Urgent: complete within 5 working days
    P4 = 4  # Routine: complete within 20 working days
    P5 = 5  # Planned works


Hazard = Literal[
    "exposed_wiring", "burning_smell_or_sparking", "water_near_electrics", "gas_smell",
    "uncontrolled_water", "sewage", "cannot_secure_home", "structural_movement",
    "total_heating_loss", "total_hot_water_loss", "partial_heating_loss",
]

Category = Literal[
    "damp_mould", "leak", "electrical", "heating_hot_water", "security", "structural",
    "gas", "plumbing_other", "pests", "fencing_garden", "communal", "other",
]

MouldExtent = Literal["small_isolated", "over_1m2", "unknown"]


# ---------------------------------------------------------------------------
# Part 2: filled by the AI from the tenant's text (extraction step)
# ---------------------------------------------------------------------------
class Issue(BaseModel):
    """One separate problem in the report. A report can contain several."""
    category: Category = Field(
        description="The kind of problem. Use 'other' only if nothing else fits.")
    room: Optional[str] = Field(
        None, description="Room or area affected, as the tenant describes it, e.g. \"son's bedroom\". Null if not stated.")
    description: str = Field(
        "", description="The problem in one sentence, close to the tenant's own words.")
    hazards: list[Hazard] = Field(
        default_factory=list,
        description=("Hazards the report describes, in the tenant's own words or the listed terms. Map everyday "
                     "descriptions to these values: 'can't lock the door' or 'window won't shut' = cannot_secure_home; "
                     "'wires showing' or 'switch hanging off' = exposed_wiring; 'water on the sockets/light' = water_near_electrics; "
                     "'water pouring in' or 'can't stop it' = uncontrolled_water; 'smell gas' = gas_smell; 'no heating at all' = "
                     "total_heating_loss. Empty if the report describes none. Do not add hazards the report doesn't describe."))
    mould_extent: Optional[MouldExtent] = Field(
        None,
        description="Damp/mould issues only. 'small_isolated' for a small patch; 'over_1m2' if it covers more than about one square metre or is described as spreading or covering a wall or ceiling; 'unknown' if the text doesn't say. Null for other categories.")
    recurring: Optional[bool] = Field(
        None, description="True if the tenant says the problem has come back after a previous repair or treatment. Null if not stated.")
    contained: Optional[bool] = Field(
        None, description="Leaks only: true if the water is contained (e.g. dripping into a bucket), false if it can't be stopped or is spreading. Null for other categories.")


class ReportFacts(BaseModel):
    """Facts extracted from a tenant's repair report. Facts only: no priority, no deadlines."""
    is_repair_report: bool = Field(
        description="True if the text reports a problem with the home that needs repair. False for questions, complaints about staff, or anything else.")
    not_repair_reason: Optional[str] = Field(
        None, description="If is_repair_report is false, one short sentence saying what the text is instead. Otherwise null.")
    issues: list[Issue] = Field(
        default_factory=list,
        description="Every separate problem in the report, one entry each. Two problems in one message means two issues. Empty if not a repair report.")
    vulnerabilities_stated: list[str] = Field(
        default_factory=list,
        description="Vulnerabilities of anyone in the household that the text states, using these words where they fit: under_5, over_75, pregnancy, respiratory, heart, immune, disability_mobility, mental_health. Only what is stated; do not infer. under_5 and over_75 need a stated age (or baby, newborn, toddler): 'my son' alone gives no age.")
    symptoms_stated: list[str] = Field(
        default_factory=list,
        description="Health symptoms or effects happening now that the tenant mentions, in their words, e.g. 'coughing at night', 'asthma worse, inhaler every night'. A diagnosis or condition on its own ('has asthma', 'has COPD') is NOT a symptom: record it only in vulnerabilities_stated. Empty if none are mentioned.")
    vulnerable_person_sleeps_in_affected_room: Optional[bool] = Field(
        None, description="True if the text says a child or vulnerable person sleeps in the affected room. Null if not stated.")
    missing_information: list[str] = Field(
        default_factory=list,
        description="Things a repairs officer would need that the report does not give, e.g. 'which room', 'how long it has been happening'.")


# ---------------------------------------------------------------------------
# Part 3: filled by the AI from one photo (photo analysis step)
# ---------------------------------------------------------------------------
class PhotoFindings(BaseModel):
    """What one photo shows, compared with the tenant's description."""
    matches_description: bool = Field(
        description="True if the photo shows the problem the tenant describes. False if it shows something else or nothing wrong.")
    hazards_seen: list[Hazard] = Field(
        default_factory=list,
        description=("Hazards clearly visible in the photo. Empty if none are visible or the photo is unclear. "
                     "Definitions (Riverside policy RHP-8, RHP-9): uncontrolled_water = water pouring, spreading or "
                     "flooding that is NOT being caught; a drip into a bucket, bowl or towel is a contained leak, not "
                     "uncontrolled_water. water_near_electrics = water on or running towards a socket, switch, light "
                     "or other electrical fitting. exposed_wiring = bare or loose wires visible."))
    mould_extent_seen: Optional[MouldExtent] = Field(
        None, description="If mould or damp is visible: its extent. Null if none is visible.")
    shows_less_than_described: bool = Field(
        False, description="True if the photo shows a clearly smaller or less serious problem than the tenant describes.")
    image_quality: Literal["clear", "poor", "unusable"] = Field(
        "clear", description="'poor' if dark, blurred or partly obscured; 'unusable' if nothing can be made out.")
    summary: str = Field(
        "", description="One sentence describing only what is visible.")


# ---------------------------------------------------------------------------
# Part 4: produced by our code from the facts above. The AI never sets these.
# ---------------------------------------------------------------------------
class IssueDecision(BaseModel):
    issue: Issue
    priority: Optional[Priority]          # None = outside the repairs policy (referral)
    rule_refs: list[str]                  # e.g. ["RHP-4", "RHP-6"]


class Decision(BaseModel):
    priority: Optional[Priority]          # highest across issues; None if every issue is a referral
    issues: list[IssueDecision]
    review_reasons: list[str]             # why a human must look closely; empty = routine review
    rule_refs: list[str]
    awaabs_law_applies: bool
    referral: Optional[str] = None        # team to refer to, for RHP-14 categories
    temporary_heating: bool = False       # RHP-7: P3 total loss in season -> heaters within 24 hours


class Deadlines(BaseModel):
    make_safe_by: Optional[datetime] = None        # P1
    investigate_by: Optional[date] = None          # P2
    complete_by: Optional[date] = None             # P3, P4
    written_summary_rule: Optional[str] = None     # P2: depends on when the investigation ends
    safety_work_rule: Optional[str] = None         # P2
    temporary_heating_by: Optional[datetime] = None  # RHP-7 heaters (B1a, full run 2 on 9 Nov)
