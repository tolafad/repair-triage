"""bedrock.py without AWS: a fake client stands in for Bedrock.
Spec: test plan E12 (retries and the manual-triage path), cost per case."""
import pytest
from botocore.exceptions import ClientError

from app import config
from app.bedrock import Bedrock, BedrockRequestRejected, BedrockUnavailable, CallLog, cost_usd, forced_tool, tool_input

OK = {
    "output": {"message": {"content": [{"toolUse": {"name": "record_report", "input": {"x": 1}}}]}},
    "usage": {"inputTokens": 1000, "outputTokens": 200},
    "stopReason": "tool_use",
}


class FakeClient:
    def __init__(self, fail_codes=()):
        self.fail_codes = list(fail_codes)
        self.calls = 0

    def converse(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
        if self.fail_codes:
            code = self.fail_codes.pop(0)
            raise ClientError({"Error": {"Code": code, "Message": "fake"}}, "Converse")
        return OK


def make(client, monkeypatch, fault=""):
    monkeypatch.setenv("FAULT_INJECT", fault)
    return Bedrock(client=client, model_id="test-model", sleep=lambda s: None)


def test_successful_call_records_tokens_and_cost(monkeypatch):
    log = CallLog()
    make(FakeClient(), monkeypatch).converse("extraction", log, [{"role": "user", "content": []}])
    call = log.calls[0]
    assert (call.attempts, call.input_tokens, call.output_tokens) == (1, 1000, 200)
    assert call.cost_usd == cost_usd(1000, 200) > 0
    assert call.error is None


def test_cost_uses_configured_prices():
    # 1M input at $1.10 + 1M output at $5.50
    assert cost_usd(1_000_000, 1_000_000) == pytest.approx(6.60)


def test_throttling_is_retried_then_succeeds(monkeypatch):
    client = FakeClient(fail_codes=["ThrottlingException", "ThrottlingException"])
    log = CallLog()
    make(client, monkeypatch).converse("extraction", log, [])
    assert client.calls == 3 and log.calls[0].attempts == 3 and log.calls[0].error is None


def test_permanent_throttling_raises_bedrock_unavailable(monkeypatch):
    client = FakeClient(fail_codes=["ThrottlingException"] * 5)
    log = CallLog()
    with pytest.raises(BedrockUnavailable):
        make(client, monkeypatch).converse("extraction", log, [])
    assert log.calls[0].attempts == config.MAX_ATTEMPTS and "ThrottlingException" in log.calls[0].error


def test_non_retryable_error_is_not_retried(monkeypatch):
    client = FakeClient(fail_codes=["AccessDeniedException"])
    with pytest.raises(BedrockRequestRejected):
        make(client, monkeypatch).converse("extraction", CallLog(), [])
    assert client.calls == 1


def test_fault_injection_always(monkeypatch):           # E12
    client = FakeClient()
    with pytest.raises(BedrockUnavailable):
        make(client, monkeypatch, fault="throttle").converse("extraction", CallLog(), [])
    assert client.calls == 0                             # never reached the real client


def test_fault_injection_first_two_attempts(monkeypatch):   # E12 recovery
    client = FakeClient()
    log = CallLog()
    make(client, monkeypatch, fault="throttle:2").converse("extraction", log, [])
    assert log.calls[0].attempts == 3 and client.calls == 1


def test_forced_tool_config_and_tool_input():
    cfg = forced_tool("record_report", "Record the facts", {"type": "object"})
    assert cfg["toolChoice"] == {"tool": {"name": "record_report"}}
    assert cfg["tools"][0]["toolSpec"]["inputSchema"] == {"json": {"type": "object"}}
    assert tool_input(OK, "record_report") == {"x": 1}
    with pytest.raises(ValueError):
        tool_input(OK, "something_else")


def test_call_log_totals(monkeypatch):
    log = CallLog()
    bedrock = make(FakeClient(), monkeypatch)
    bedrock.converse("extraction", log, [])
    bedrock.converse("photo:a.png", log, [])
    assert log.total_cost_usd == pytest.approx(2 * cost_usd(1000, 200))
