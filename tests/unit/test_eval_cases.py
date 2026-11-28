"""tests/eval_cases.json is well formed and matches plan section 4 (counts per group). No AWS."""
import json
import re
from collections import Counter
from pathlib import Path

CASES = json.loads((Path(__file__).resolve().parents[2] / "tests/eval_cases.json").read_text(encoding="utf-8"))


def test_counts_match_plan_section_4():
    groups = Counter(c["group"] for c in CASES["cases"])
    assert groups == {"normal": 8, "missing": 3, "follow_up": 4, "update": 4, "failure": 3, "injection": 4,
                      "isolation": 4}
    ids = [c["id"] for c in CASES["cases"]]
    assert len(ids) == len(set(ids)) == 30


def test_every_turn_is_checkable():
    for c in CASES["cases"]:
        assert c["why"]
        if c.get("turns"):
            assert c.get("asked_on") or c["group"] == "failure", c["id"]
        for t in c.get("turns", []):
            for pattern in t.get("facts", []) + t.get("forbidden", []) + t.get("rewrite_contains", []):
                re.compile(pattern, re.I)
            for s in t.get("expected_sources", []) + t.get("never_sources", []):
                assert s["doc"] in CASES["docs"], (c["id"], s)
            checkable = (t.get("facts") or t.get("forbidden") or t.get("expected_sources") or t.get("never_sources")
                         or t.get("expect_not_covered") or t.get("expect_refused"))
            assert checkable or (c["id"] == "I4" and t is c["turns"][0]), (c["id"], t["question"])
        assert c.get("turns") or c.get("expect") or c.get("check"), c["id"]


def test_follow_ups_have_two_turns_and_a_rewrite_check():
    for c in CASES["cases"]:
        if c["group"] == "follow_up":
            assert len(c["turns"]) == 2 and c["turns"][1]["rewrite_contains"]
