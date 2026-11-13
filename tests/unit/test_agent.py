"""agent.py with scripted model turns: tools run, results go back, the summary is validated."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fakes import FakeSearch, ScriptedClient, tool_call

from app.agent import MAX_SEARCHES, MAX_TURNS, AgentFailed, write_summary
from app.bedrock import Bedrock, CallLog

UK = ZoneInfo("Europe/London")
PROPERTY = {"property_ref": "RH-10482", "home": "flat", "household": [{"role": "child", "age": 3}], "repairs": []}
DECISION = {"priority": 3, "review_reasons": [], "referral": None, "awaabs_law_applies": False}
DEADLINES = {"complete_by": "2026-11-16"}
SUMMARY = {"summary": "A contained leak is urgent [S1].", "citations": [{"id": "S1", "supports": "P3"}]}


def run(*responses, search=None):
    client = ScriptedClient(*responses)
    result = write_summary(Bedrock(client=client, model_id="m", sleep=lambda s: None), CallLog(),
                           search or FakeSearch(), PROPERTY, "Leak into a bucket.", {"issues": []}, [],
                           DECISION, DEADLINES, datetime(2026, 11, 9, 10, tzinfo=UK))
    return result, client


def test_search_then_submit(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    result, client = run(tool_call("search_policy", {"query": "contained leak"}), tool_call("submit_summary", SUMMARY))
    assert result.summary.citations[0].id == "S1" and result.turns == 2
    # the passages went back to the model as a tool result, numbered
    tool_result = client.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert "[S1]" in tool_result["content"][0]["text"]
    # the decision is in the first message as fixed facts
    first = client.requests[0]["messages"][0]["content"][0]["text"]
    assert "P3 Urgent" in first and "Monday 16 November 2026" in first and "<report>" in first


def test_property_history_is_bound_to_this_case(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    _, client = run(tool_call("get_property_history", {"property_ref": "RH-99999"}), tool_call("submit_summary", SUMMARY))
    text = client.requests[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert '"age": 3' in text          # this case's household, whatever ID the model asked for


def test_submit_is_forced_on_the_last_turn(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    searches = [tool_call("search_policy", {"query": f"q{i}"}) for i in range(MAX_TURNS - 1)]
    _, client = run(*searches, tool_call("submit_summary", SUMMARY))
    assert client.requests[0]["toolConfig"]["toolChoice"] == {"any": {}}
    assert client.requests[-1]["toolConfig"]["toolChoice"] == {"tool": {"name": "submit_summary"}}


def test_invalid_summary_gets_one_correction(monkeypatch):     # E12b, full run 2 (9 Nov)
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    result, client = run(tool_call("submit_summary", {"citations": "not a list"}), tool_call("submit_summary", SUMMARY))
    assert result.summary.summary == SUMMARY["summary"] and result.turns == 2
    error = client.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert error["status"] == "error" and "summary" in error["content"][0]["text"]
    assert result.tool_calls[0]["error"]


def test_invalid_summary_twice_fails(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    bad = tool_call("submit_summary", {"citations": "not a list"})
    with pytest.raises(AgentFailed, match="did not match the schema"):
        run(bad, bad)


def test_no_tool_call_fails(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    text_only = {"output": {"message": {"role": "assistant", "content": [{"text": "Hello"}]}},
                 "usage": {"inputTokens": 1, "outputTokens": 1}, "stopReason": "end_turn"}
    with pytest.raises(AgentFailed):
        run(text_only)


def test_searches_are_capped_in_code(monkeypatch):
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    searches = [tool_call("search_policy", {"query": f"q{i}"}) for i in range(MAX_SEARCHES + 1)]
    search = FakeSearch()
    result, client = run(*searches, tool_call("submit_summary", SUMMARY), search=search)
    assert len(search.queries) == MAX_SEARCHES
    refused = client.requests[MAX_SEARCHES + 1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert "Search limit reached" in refused
    assert result.tool_calls[MAX_SEARCHES]["refused"] is True


def test_search_failure_is_reported_to_the_model_not_raised(monkeypatch):       # E14
    monkeypatch.delenv("FAULT_INJECT", raising=False)

    class Down(FakeSearch):
        def search(self, query):
            raise RuntimeError("kb down")

    result, client = run(tool_call("search_policy", {"query": "leak"}), tool_call("submit_summary", SUMMARY),
                         search=Down())
    assert result.search_failed is True
    sent = client.requests[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert "unavailable" in sent and "own knowledge" in sent
