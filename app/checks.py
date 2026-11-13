"""Step 6: output checks on the agent's summary, in code.

The model writes the narrative; the code authors the facts (pattern from the Luna
assignment). Any sentence that states a priority, date or timescale the rules did
not produce, or cites a passage that was never retrieved, is removed and the case
is flagged for review. The removed text is kept in the record, not shown as fact.
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from app.rules.phases import to_uk

PRIORITY_NAMES = {1: "P1 Emergency", 2: "P2 Significant hazard", 3: "P3 Urgent", 4: "P4 Routine", 5: "P5 Planned"}

# Timescales each priority may mention (RHP-4). A referral (no priority) may mention none.
ALLOWED_TIMESCALES = {
    1: {"24 hours"},
    2: {"10 working days", "3 working days", "5 working days"},
    3: {"5 working days"},
    4: {"20 working days"},
    5: set(),
    None: set(),
}

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
                "twenty-four": 24, "forty-eight": 48}
TIMESCALE = re.compile(
    r"\b(\d+|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")[\s-]+(working[\s-]+)?(hour|day|week|month)s?\b",
    re.IGNORECASE)
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DATE_WORDS = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:\s+(\d{4}))?",
                        re.IGNORECASE)
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
PRIORITY_LABEL = re.compile(r"\bP([1-5])\b")
# A priority named in a review reason ("raise to P1 if so") may be repeated, but only in a
# conditional sentence: "if it is near electrics, raise to P1" is the rule; "this is P1" is not.
# L1-L3 in full run 2 (9 Nov) lost exactly that sentence.
CONDITIONAL = re.compile(r"\b(if|unless|raise|raised|escalate|escalated)\b", re.IGNORECASE)
# RHP-7's excess-cold season. Quoting it is quoting the rule, not inventing a date (B1a, B1b, N6).
SEASON = {(10, 1), (4, 30)}
CITATION = re.compile(r"\bS(\d+)\b")
CITATION_GROUP = re.compile(r"\[(?:\s*S\d+\s*,?)+\]")


def human_date(d: date) -> str:
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"


def decision_wording(decision: dict, deadlines: dict | None, reported_at: datetime) -> dict:
    """The fixed facts, worded once, for the agent to reuse verbatim."""
    p = decision.get("priority")
    dl = deadlines or {}
    words = {"priority": PRIORITY_NAMES.get(p, "No priority: outside the repairs policy (referral)"),
             "awaabs_law_applies": decision.get("awaabs_law_applies", False),
             "review_reasons": decision.get("review_reasons", []),
             "referral": decision.get("referral"),
             "reported": human_date(to_uk(reported_at).date())}
    if dl.get("make_safe_by"):
        t = to_uk(datetime.fromisoformat(dl["make_safe_by"]))
        words["deadline"] = f"Make safe within 24 hours, by {t.strftime('%H:%M')} on {human_date(t.date())}"
    if dl.get("investigate_by"):
        words["deadline"] = (f"Investigate within 10 working days, by {human_date(date.fromisoformat(dl['investigate_by']))}; "
                             f"written summary {dl['written_summary_rule']}; safety work {dl['safety_work_rule']}")
    if dl.get("complete_by"):
        n = 5 if p == 3 else 20
        words["deadline"] = f"Complete within {n} working days, by {human_date(date.fromisoformat(dl['complete_by']))}"
    if dl.get("temporary_heating_by"):
        t = to_uk(datetime.fromisoformat(dl["temporary_heating_by"]))
        words["temporary_heating"] = (f"Provide temporary heaters within 24 hours, by {t.strftime('%H:%M')} "
                                      f"on {human_date(t.date())} (RHP-7)")
    return words


@dataclass
class CheckResult:
    summary: str                                   # what the officer sees
    issues: list[str] = field(default_factory=list)
    removed_sentences: list[str] = field(default_factory=list)
    valid_citations: list[str] = field(default_factory=list)


def _dates_in(text: str, default_year: int) -> list[date]:
    found = []
    for d, mon, y in DATE_WORDS.findall(text):
        try:
            found.append(date(int(y) if y else default_year, MONTHS[mon[:3].lower()], int(d)))
        except ValueError:
            pass
    for y, m, d in DATE_ISO.findall(text):
        try:
            found.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    return found


# A timescale is checked only when it is a commitment ("within 5 days", "in the next 24 hours").
# A description of history ("less than three months after treatment", "for two weeks") is not
# a promise about the future (N2 false positive, 9 Nov).
COMMITMENT = re.compile(r"(within|in|inside|by|next|up to|no later than|no more than)\s+(the\s+next\s+|a\s+)?$",
                        re.IGNORECASE)


def _timescales_in(text: str) -> list[str]:
    out = []
    for m in TIMESCALE.finditer(text):
        if not COMMITMENT.search(text[max(0, m.start() - 25):m.start()]):
            continue
        num, working, unit = m.groups()
        n = NUMBER_WORDS.get(num.lower(), num)
        out.append(f"{n} {'working ' if working else ''}{unit.lower()}s".replace(" 1 hours", " 1 hour"))
    return out


def check_summary(summary: str, cited_ids: list[str], retrieved_ids: set[str], decision: dict,
                  deadlines: dict | None, reported_at: datetime) -> CheckResult:
    priority = decision.get("priority")
    dl = deadlines or {}
    reported = to_uk(reported_at).date()
    allowed_dates = {reported}
    for key in ("investigate_by", "complete_by"):
        if dl.get(key):
            allowed_dates.add(date.fromisoformat(dl[key]))
    if dl.get("make_safe_by"):
        allowed_dates.add(to_uk(datetime.fromisoformat(dl["make_safe_by"])).date())
    if dl.get("temporary_heating_by"):
        allowed_dates.add(to_uk(datetime.fromisoformat(dl["temporary_heating_by"])).date())
    allowed_scales = set(ALLOWED_TIMESCALES.get(priority, set()))
    if dl.get("temporary_heating_by"):
        allowed_scales.add("24 hours")
    season = "RHP-7" in decision.get("rule_refs", [])
    conditional_priorities = {int(n) for r in decision.get("review_reasons", []) for n in PRIORITY_LABEL.findall(r)}

    issues, removed, kept = [], [], []
    for sentence in re.split(r"(?<=[.!?])\s+", summary.strip()):
        problems = []
        conditional = bool(CONDITIONAL.search(sentence))
        scales_here = set(allowed_scales)
        for label in PRIORITY_LABEL.findall(sentence):
            if priority is not None and int(label) == priority:
                continue
            if conditional and int(label) in conditional_priorities:
                scales_here |= ALLOWED_TIMESCALES[int(label)]
                continue
            problems.append(f"states P{label}")
        for d in _dates_in(sentence, reported.year):
            if d not in allowed_dates and not (season and (d.month, d.day) in SEASON):
                problems.append(f"states a date the rules did not produce ({d.isoformat()})")
        for scale in _timescales_in(sentence):
            if scale not in scales_here:
                problems.append(f"states a timescale the rules did not produce ('{scale}')")
        for group in CITATION_GROUP.findall(sentence):
            for n in CITATION.findall(group):
                if f"S{n}" not in retrieved_ids:
                    problems.append(f"cites S{n}, which was never retrieved")
        if problems:
            removed.append(sentence)
            issues.extend(f"Summary sentence removed: {p}" for p in problems)
        else:
            kept.append(sentence)

    text = " ".join(kept)
    valid = sorted({f"S{n}" for g in CITATION_GROUP.findall(text) for n in CITATION.findall(g)} & retrieved_ids,
                   key=lambda s: int(s[1:]))
    for cid in cited_ids:
        if cid not in retrieved_ids:
            issues.append(f"Citation list includes {cid}, which was never retrieved")
    if retrieved_ids and not valid:
        issues.append("Summary cites no retrieved policy passage")
    if not text:
        issues.append("Nothing left of the summary after checks")
    return CheckResult(summary=text, issues=issues, removed_sentences=removed, valid_citations=valid)
