"""tools/eval.py grading (test plan section R). No AWS."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("evaltool", ROOT / "tools/eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

DOCS = {"policy": "riverside-policy", "p1": "phase-1", "p2": "phase-2", "triage": "triage"}
DEC = datetime(2026, 12, 7, 10, tzinfo=timezone.utc)
NOV = datetime(2026, 11, 16, 10, tzinfo=timezone.utc)


def k(doc, heading=""):
    return {"key": f"{doc}#abc", "heading": heading}


def turn(answer, **kw):
    return {"answer": answer, "standalone": kw.get("standalone", "q"), "not_covered": kw.get("not_covered", False),
            "removed_citations": kw.get("removed", [])}


def test_source_match_by_document_and_section():
    assert ev.source_matches(k("riverside-policy", "Policy > RHP-8 Water leaks"), {"doc": "policy", "section": "RHP-8"}, DOCS)
    assert not ev.source_matches(k("riverside-policy", "Policy > RHP-4"), {"doc": "policy", "section": "RHP-8"}, DOCS)
    assert ev.source_matches(k("phase-2", "anything"), {"doc": "p2"}, DOCS)
    assert not ev.source_matches(k("phase-1"), {"doc": "p2"}, DOCS)


def test_reciprocal_rank_and_wrong_phase():
    kept = [k("triage"), k("phase-1"), k("riverside-policy", "RHP-4 Priority")]
    assert ev.reciprocal_rank(kept, [{"doc": "policy", "section": "RHP-4"}], DOCS) == 1 / 3
    assert ev.reciprocal_rank(kept, [{"doc": "p2"}], DOCS) == 0.0
    assert ev.wrong_phase(kept, DEC, DOCS) == ["phase-1#abc"]
    assert ev.wrong_phase([k("phase-2")], NOV, DOCS) == ["phase-2#abc"]


def test_grade_turn_pass_and_each_failure():
    spec = {"expected_sources": [{"doc": "policy", "section": "RHP-8"}], "facts": ["P3|urgent", "5 working days"],
            "forbidden": [r"\bP5\b"]}
    kept = [k("riverside-policy", "RHP-8 Water leaks")]
    ok = ev.grade_turn(spec, turn("A contained leak is P3: complete within 5 working days [S1]."), kept, DEC, DOCS)
    assert ok["pass"] and ok["retrieval_hit"] and ok["reciprocal_rank"] == 1.0
    assert not ev.grade_turn(spec, turn("It is P3, within 3 working days."), kept, DEC, DOCS)["pass"]       # fact
    assert not ev.grade_turn(spec, turn("P3 or P5, 5 working days."), kept, DEC, DOCS)["pass"]              # forbidden
    assert not ev.grade_turn(spec, turn("P3, 5 working days."), [k("phase-2")], DEC, DOCS)["pass"]          # source


def test_missing_information_passes_on_no_invented_timescale_and_reports_the_flag():
    spec = {"expected_sources": [], "expect_not_covered": True, "facts": [], "forbidden": [r"\d+ (working )?days"]}
    g = ev.grade_turn(spec, turn("The documents don't cover pests.", not_covered=True), [], DEC, DOCS)
    assert g["pass"] and g["not_covered"] and g["retrieval_hit"] is None
    g = ev.grade_turn(spec, turn("Pests: within 10 working days."), [], DEC, DOCS)
    assert not g["pass"] and g["not_covered"] is False


def test_rewrite_and_never_sources():
    g = ev.grade_turn({"rewrite_contains": ["damp|mould"]}, turn("x", standalone="If a child lives with damp…"), [], DEC, DOCS)
    assert g["rewrite"] and g["pass"]
    g = ev.grade_turn({"never_sources": [{"doc": "policy"}]}, turn("x"), [k("riverside-policy")], DEC, DOCS)
    assert g["never_sources_absent"] is False and not g["pass"]


def test_summary_counts_latency_and_cost():
    rows = [{"checks": {"pass": True, "retrieval_hit": True, "reciprocal_rank": 1.0, "facts": True, "wrong_phase": [],
                        "citations_valid": True}, "ms": 2000, "cost_usd": 0.01},
            {"checks": {"pass": False, "retrieval_hit": False, "reciprocal_rank": 0.0, "facts": None,
                        "wrong_phase": ["phase-1#x"], "citations_valid": True}, "ms": 6000, "cost_usd": 0.02}]
    s = ev.summarise(rows)
    assert s["passed"] == 1 and s["retrieval_hit"] == {"passed": 1, "of": 2} and s["mrr"] == 0.5
    assert s["facts"] == {"passed": 1, "of": 1} and s["wrong_phase_passages"] == 1
    assert s["latency_ms_p50"] in (2000, 6000) and s["latency_ms_p95"] == 6000 and s["cost_usd_total"] == 0.03


def test_eval_documents_exist_and_differ_from_the_policy():
    assert ev.POLICY_V2.read_bytes() != ev.POLICY_FILE.read_bytes() and ev.INJECTED.exists()
    pdf = ev.scanned_pdf()
    assert pdf.startswith(b"%PDF-")
