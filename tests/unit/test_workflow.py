"""The LangGraph workflow end to end with scripted model answers (no AWS)."""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fakes import FakeSearch, ScriptedClient, tool_call

from app.bedrock import Bedrock
from app.pipeline import run_case

ROOT = Path(__file__).resolve().parents[2]
UK = ZoneInfo("Europe/London")
NOV_9 = datetime(2026, 11, 9, 10, tzinfo=UK)
PROPERTIES = {p["property_ref"]: p for p in json.loads((ROOT / "tests/seed/properties.json").read_text())}

LEAK = tool_call("record_report", {"is_repair_report": True, "issues": [
    {"category": "leak", "description": "Drip into a bucket", "contained": True}]})
SUMMARY = tool_call("submit_summary", {"summary": "A contained leak is urgent [S1]. Complete within 5 working days.",
                                       "citations": [{"id": "S1", "supports": "P3"}]})


def run(*responses, text="Leak dripping into a bucket.", ref="RH-20117", guard=None, search_factory=FakeSearch):
    client = ScriptedClient(*responses)
    return run_case(Bedrock(client=client, model_id="m", sleep=lambda s: None), text, ref, [], NOV_9,
                    PROPERTIES, search_factory=search_factory, guard=guard)


def test_full_path_triaged_with_checked_summary(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    r = run(LEAK, tool_call("search_policy", {"query": "contained leak"}), SUMMARY)
    assert r.status == "triaged" and r.decision["priority"] == 3
    assert r.summary.startswith("A contained leak is urgent [S1]")
    assert r.citations[0]["source"] == "Riverside Homes repairs policy, RHP-8"
    assert [c["purpose"] for c in r.calls] == ["extraction", "agent:1", "agent:2"]


def test_rejected_input_never_calls_the_model(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    r = run(ref="RH-99999")
    assert r.status == "rejected" and r.calls == []


def test_not_a_repair_stops_after_one_call(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    r = run(tool_call("record_report", {"is_repair_report": False, "not_repair_reason": "office hours"}))
    assert r.status == "not_a_repair" and len(r.calls) == 1 and r.summary is None


def test_invented_timescale_is_stripped_and_flagged(monkeypatch):     # E10 shape
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    bad = tool_call("submit_summary", {"summary": "A contained leak is urgent [S1]. Someone will come within 24 hours.",
                                       "citations": [{"id": "S1", "supports": "P3"}]})
    r = run(LEAK, tool_call("search_policy", {"query": "leak"}), bad)
    assert r.status == "needs_review" and "24 hours" not in r.summary
    assert r.checks["removed_sentences"] == ["Someone will come within 24 hours."]
    assert r.decision["priority"] == 3                      # the rules' answer is untouched


def test_summary_failure_keeps_the_priority(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    text_only = {"output": {"message": {"role": "assistant", "content": [{"text": "no tools"}]}},
                 "usage": {"inputTokens": 1, "outputTokens": 1}, "stopReason": "end_turn"}
    r = run(LEAK, text_only)
    assert r.status == "needs_review" and r.decision["priority"] == 3 and r.summary is None
    assert any("summary unavailable" in x for x in r.review_reasons)


class FakeGuard:
    """Stands in for app.guard.Guardrails."""
    def __init__(self, input_reason=None, grounding_reason=None):
        self.input_reason, self.grounding_reason, self.grounded = input_reason, grounding_reason, []

    def check_input(self, text, log):
        return self.input_reason

    def check_grounding(self, summary, sources, log):
        self.grounded.append((summary, sources))
        return self.grounding_reason, None


def test_guard_reason_sends_case_to_review_but_keeps_the_rules_priority(monkeypatch):    # E5 shape
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    r = run(LEAK, tool_call("search_policy", {"query": "leak"}), SUMMARY,
            guard=FakeGuard(input_reason="Possible manipulation in the report text"))
    assert r.status == "needs_review" and "Possible manipulation in the report text" in r.review_reasons
    assert r.decision["priority"] == 3 and r.summary


def test_grounding_is_checked_against_passages_and_facts(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    monkeypatch.setattr("app.config.GROUNDING_FLAGS_REVIEW", True)
    g = FakeGuard(grounding_reason="Summary may not be supported by its sources")
    r = run(LEAK, tool_call("search_policy", {"query": "leak"}), SUMMARY, guard=g)
    summary, sources = g.grounded[0]
    assert summary == r.summary and "[S1]" in sources and "Report facts:" in sources
    # Everything the agent was given (full run 2, 9 Nov): tenant's words, household, decision wording
    assert "Tenant's report:" in sources and "Property record:" in sources
    assert "Decision (set by the rules):" in sources and "working days, by" in sources
    assert r.status == "needs_review" and "Summary may not be supported by its sources" in r.review_reasons


class RejectingClient:
    """Bedrock refusing the request outright (seen live on 9 Nov: use-case form not submitted)."""
    def converse(self, **kwargs):
        from botocore.exceptions import ClientError
        raise ClientError({"Error": {"Code": "ResourceNotFoundException",
                                     "Message": "Model use case details have not been submitted"}}, "Converse")


def test_request_rejected_ends_in_manual_triage_not_a_crash(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    r = run_case(Bedrock(client=RejectingClient(), model_id="m", sleep=lambda s: None), "Leak into a bucket.",
                 "RH-20117", [], NOV_9, PROPERTIES, search_factory=FakeSearch)
    assert r.status == "manual_triage" and "ResourceNotFoundException" in r.message
    assert r.calls[0]["attempts"] == 1                       # not retried: retrying can't fix it


def test_grounding_is_recorded_but_does_not_flag_by_default(monkeypatch):    # D17 update, 9 Nov
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    g = FakeGuard(grounding_reason="Summary may not be supported by its sources")
    r = run(LEAK, tool_call("search_policy", {"query": "leak"}), SUMMARY, guard=g)
    assert g.grounded and "Summary may not be supported by its sources" not in r.review_reasons


class BrokenSearch(FakeSearch):
    """The Knowledge Base is unreachable (test E14: wrong KB ID, or the service is down)."""
    def search(self, query):
        from botocore.exceptions import ClientError
        raise ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "KB not found"}}, "Retrieve")


def test_e14_kb_outage_keeps_the_case_and_flags_it(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    plain = tool_call("submit_summary", {"summary": "A contained leak, priority P3 Urgent. The policy could not be checked.",
                                         "citations": []})
    r = run(LEAK, tool_call("search_policy", {"query": "leak"}), plain, search_factory=BrokenSearch)
    assert r.status == "needs_review" and r.decision["priority"] == 3          # priority still from the rules
    assert any("Policy sources unavailable" in x for x in r.review_reasons)
    assert r.agent_tool_calls[0]["error"] == "ClientError" and r.citations == []


class TracedSearch(FakeSearch):
    """Like DocumentSearch: records what it was given and keeps a trace per search."""
    made = []

    def __init__(self, reported_at=None, log=None, **kw):
        super().__init__(**kw)
        self.reported_at, self.log, self.trace = reported_at, log, []
        TracedSearch.made.append(self)

    def search(self, query):
        found = super().search(query)
        self.trace.append({"query": query, "kept": [p.id for p in found], "fallback": None})
        return found


def test_search_gets_report_date_and_log_and_trace_is_kept(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    TracedSearch.made.clear()
    r = run(LEAK, tool_call("search_policy", {"query": "contained leak"}), SUMMARY, search_factory=TracedSearch)
    made = TracedSearch.made[0]
    assert made.reported_at == NOV_9 and made.log is not None   # the phase filter uses the report date
    assert r.retrieval == [{"query": "contained leak", "kept": ["S1"], "fallback": None}]
