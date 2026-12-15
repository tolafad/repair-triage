"""Section Q of docs/test-plan.md: tracing, masking and request IDs. No network: a real LangSmith
client is given a fake HTTP session, so the tests read exactly the bytes that would be sent."""
import ast
import dataclasses
import json
import logging
from pathlib import Path

import pytest
import requests
from langsmith import Client

from app import tracing
from app.tracing import EU_ENDPOINT, LangSmithTracer, NullTracer, TracingConfigError, mask, mask_text
from tests.unit.test_workflow import LEAK, SUMMARY, run
from tests.unit.fakes import tool_call

TENANT = ("My name is Sarah Jones, I live at RH-20117, SE1 7PB. Call 07700 900123 or sarah.jones@example.com. "
          "Leak dripping into a bucket.")
SECRETS = ["Sarah", "Jones", "RH-20117", "SE1 7PB", "07700 900123", "sarah.jones@example.com"]


class FakeSession(requests.Session):
    """Records every request the LangSmith client makes and answers 200."""
    def __init__(self, fail=False):
        super().__init__()
        self.sent, self.fail = [], fail

    def request(self, method, url, *a, **kw):
        if self.fail:
            raise requests.ConnectionError("LangSmith unreachable")
        body = kw.get("data") or kw.get("json") or b""
        self.sent.append((method, url, body if isinstance(body, bytes) else json.dumps(body).encode()))
        r = requests.Response()
        r.status_code, r._content, r.url = 200, b"{}", url
        return r


def real_client(session):
    return Client(api_url=EU_ENDPOINT, api_key="test-key", session=session, auto_batch_tracing=False,
                  hide_inputs=mask, hide_outputs=mask, hide_metadata=mask)


@pytest.fixture
def traced(monkeypatch):
    """The app traced through a real client with a fake session; restored afterwards."""
    for var in tracing.LANGSMITH_SWITCHES + tracing.ENDPOINT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    session = FakeSession()
    tracing.set_tracer(LangSmithTracer(real_client(session), "test-project"))
    yield session
    tracing.set_tracer(NullTracer())


def runs(session):
    """Every run body sent, decoded."""
    return [json.loads(body) for _, _, body in session.sent if body]


# --- Q1 to Q3: switching on safely -------------------------------------------------------------


def test_q1_off_by_default_sends_nothing(monkeypatch):
    for var in tracing.LANGSMITH_SWITCHES + tracing.ENDPOINT_VARS:
        monkeypatch.delenv(var, raising=False)
    made = []
    t = tracing.configure("off", "p", client_factory=lambda **kw: made.append(kw))
    assert isinstance(t, NullTracer) and made == []
    with t.span("x", inputs={"text": TENANT}) as span:
        span.end({"ok": True})


class FakeSSM:
    def __init__(self, error=None):
        self.error = error

    def get_parameter(self, Name, WithDecryption):
        if self.error:
            raise self.error
        assert Name == tracing.KEY_PARAMETER and WithDecryption
        return {"Parameter": {"Value": "secret-key"}}


def test_q1_langsmith_mode_uses_eu_endpoint_and_mask_hooks(monkeypatch):
    for var in tracing.LANGSMITH_SWITCHES + tracing.ENDPOINT_VARS:
        monkeypatch.delenv(var, raising=False)
    made = []
    try:
        t = tracing.configure("langsmith", "proj", ssm_client=FakeSSM(), client_factory=lambda **kw: made.append(kw) or object())
        assert isinstance(t, LangSmithTracer) and t.project == "proj"
        kw = made[0]
        assert kw["api_url"] == EU_ENDPOINT and kw["api_key"] == "secret-key"
        assert kw["hide_inputs"] is mask and kw["hide_outputs"] is mask and kw["hide_metadata"] is mask
    finally:
        tracing.set_tracer(NullTracer())


@pytest.mark.parametrize("var, value", [("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com"),
                                        ("LANGCHAIN_ENDPOINT", "https://api.smith.langchain.com/"),
                                        ("LANGSMITH_TRACING", "true"), ("LANGCHAIN_TRACING_V2", "true")])
def test_q2_us_endpoint_or_langsmith_switch_refused(monkeypatch, var, value):
    for v in tracing.LANGSMITH_SWITCHES + tracing.ENDPOINT_VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv(var, value)
    with pytest.raises(TracingConfigError):
        tracing.configure("off", "p")     # refused even with tracing off: it would bypass our client


def test_q2_eu_endpoint_variable_allowed(monkeypatch):
    monkeypatch.setenv("LANGSMITH_ENDPOINT", EU_ENDPOINT + "/")
    tracing.check_environment()


def test_q3_missing_key_refused_not_silently_untraced(monkeypatch):
    for var in tracing.LANGSMITH_SWITCHES + tracing.ENDPOINT_VARS:
        monkeypatch.delenv(var, raising=False)
    from botocore.exceptions import ClientError
    err = ClientError({"Error": {"Code": "ParameterNotFound", "Message": "secret-key-shaped text"}}, "GetParameter")
    with pytest.raises(TracingConfigError, match="can't be read") as exc:
        tracing.configure("langsmith", "p", ssm_client=FakeSSM(err))
    assert "secret" not in str(exc.value)
    with pytest.raises(TracingConfigError):
        tracing.configure("datadog", "p")


# --- Q4 to Q6: masking -----------------------------------------------------------------------------


def test_q4_tenant_details_masked_repair_words_kept():
    out = mask_text(TENANT)
    for s in SECRETS:
        assert s not in out
    for token in ("[NAME]", "[PROPERTY]", "[POSTCODE]", "[PHONE]", "[EMAIL]"):
        assert token in out
    assert "Leak dripping into a bucket." in out


@pytest.mark.parametrize("text, hidden", [
    ("I'm Tom Baker and the boiler is broken", "Tom Baker"),
    ("Mrs Okafor in flat 3 has no heating", "Okafor"),
    ("ring +44 7700 900123", "7700 900123"),
    ("property RH10482", "RH10482"),
    ("postcode m1 1ae", "m1 1ae"),
])
def test_q4_other_shapes(text, hidden):
    assert hidden not in mask_text(text)


def test_q5_nested_values_and_photos():
    value = {"state": {"text": TENANT, "photos": [("p.jpg", b"\xff" * 1234)],
                       "facts": [{"description": "Mrs Jones says"}], "sub": Sub(TENANT)}, "n": 3, "ok": True}
    out = mask(value)
    assert out["state"]["photos"] == [["p.jpg", {"bytes": 1234}]]
    assert "Sarah" not in json.dumps(out) and "Jones" not in json.dumps(out)
    assert out["n"] == 3 and out["ok"] is True
    assert "Sarah" not in mask(Opaque())


@dataclasses.dataclass
class Sub:
    text: str


class Opaque:
    def __str__(self):
        return "Opaque(text='My name is Sarah Jones')"


def test_q5_known_gap_a_bare_name_with_no_cue_is_not_masked():
    # Recorded in the test plan: a name with no cue ("my name is", "Mrs", ...) gets through.
    assert "Sarah Jones" in mask_text("Sarah Jones says the ceiling is wet")


def test_q6_policy_text_and_rule_output_unchanged():
    policy = "RHP-8: a contained leak is P3; complete within 5 working days. Significant hazards: investigate in 10 working days."
    rules = {"priority": 3, "deadlines": {"complete_by": "2026-11-16"}}
    assert mask_text(policy) == policy and mask(rules) == rules


# --- Q7, Q8: what is sent ---------------------------------------------------------------------------


def test_q7_triage_run_traced_nested_and_masked(traced):
    r = run(LEAK, tool_call("search_policy", {"query": "contained leak"}), SUMMARY, text=TENANT)
    assert r.status in ("triaged", "needs_review")
    bodies = runs(traced)
    assert all(url.startswith(EU_ENDPOINT) for _, url, _ in traced.sent)
    names = {b.get("name") for b in bodies}
    assert {"triage", "bedrock:extraction", "bedrock:agent:1"} <= names
    assert {"validate", "extract", "rules", "agent", "check"} <= names        # LangGraph node spans
    root = next(b for b in bodies if b.get("name") == "triage" and b.get("parent_run_id") is None)
    children = [b for b in bodies if b.get("trace_id") == root["id"] and b["id"] != root["id"]]
    assert children
    llm = [b for b in bodies if b.get("name") == "bedrock:extraction" and b.get("outputs")]
    assert llm and llm[0]["outputs"]["input_tokens"] == 100 and llm[0]["outputs"]["cost_usd"] > 0
    everything = b"".join(body for _, _, body in traced.sent).decode()
    for s in SECRETS:
        assert s not in everything, s


def test_q8_assistant_answer_traced_and_masked(traced, tmp_path):
    from tests.unit.test_assistant import answer, make
    a, _, _ = make(tmp_path, answer())
    a.ask("anna", "Tenant Mrs Okafor at RH-10482 has black mould, how fast must we act?")
    bodies = runs(traced)
    names = {b.get("name") for b in bodies}
    assert {"assistant", "bedrock:assistant"} <= names
    done = [b for b in bodies if b.get("name") == "assistant" and b.get("outputs")]
    assert done[0]["outputs"]["context"]["dropped"] == [] and "thread_id" in done[0]["outputs"]
    everything = b"".join(body for _, _, body in traced.sent).decode()
    assert "Okafor" not in everything and "RH-10482" not in everything


def test_q8_search_span_records_the_retrieval_trace(traced):
    from tests.unit.test_retrieval import items, make_search, scores
    search, _, _, _ = make_search(items(), scores([0.5] * 20))
    search.search("black mould")
    done = [b for b in runs(traced) if b.get("name") == "search" and b.get("outputs")]
    assert done[0]["run_type"] == "retriever" and len(done[0]["outputs"]["trace"]["retrieved"]) == 20
    assert len(done[0]["outputs"]["documents"]) == 4


def llm_versions(session):
    """span name -> prompt_version, for every model span sent."""
    return {b["name"]: b["extra"]["metadata"].get("prompt_version")
            for b in runs(session) if b.get("name", "").startswith("bedrock:") and b.get("extra")}


def test_q14_triage_spans_name_their_prompt_versions(traced):
    run(LEAK, tool_call("search_policy", {"query": "contained leak"}), SUMMARY, text=TENANT)
    found = llm_versions(traced)
    assert found["bedrock:extraction"] == "extraction_v3" and found["bedrock:agent:1"] == "agent_v2"
    root = next(b for b in runs(traced) if b.get("name") == "triage" and b.get("outputs"))
    assert root["outputs"]["prompt_versions"] == {"extraction": "extraction_v3", "vision": "vision_v2",
                                                  "agent": "agent_v2"}


def test_q14_assistant_rewrite_and_answer_versions(traced, tmp_path):
    from tests.unit.test_assistant import answer, make
    a, _, _ = make(tmp_path, answer(), tool_call("record_standalone_question", {"question": "Damp, child?"}),
                   answer())
    tid, _ = a.ask("anna", "How fast for damp?")
    _, turn = a.ask("anna", "And for a child?", tid)
    found = llm_versions(traced)
    assert found["bedrock:rewrite"] == "rewrite_v1" and found["bedrock:assistant"] == "assistant_v2"
    assert [c["prompt_version"] for c in turn["calls"]] == ["rewrite_v1", "assistant_v2"]
    done = [b for b in runs(traced) if b.get("name") == "assistant" and b.get("outputs")]
    assert done[-1]["outputs"]["prompt_version"] == "assistant_v2"


def test_q14_rerank_span_version(traced):
    from tests.unit.test_retrieval import items, make_search, scores
    search, _, _, _ = make_search(items(), scores([0.5] * 20))
    search.search("black mould")
    assert llm_versions(traced)["bedrock:rerank"] == "rerank_v1"


def test_q14_no_model_call_without_a_prompt_version():
    """Covers the calls the tests above don't make (summary, labels, photos) and any added later."""
    app = Path(__file__).resolve().parents[2] / "app"
    calls = [(f.name, node) for f in app.rglob("*.py")
             for node in ast.walk(ast.parse(f.read_text(encoding="utf-8")))
             if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "converse"
             and getattr(node.func.value, "attr", getattr(node.func.value, "id", "")) == "bedrock"]
    assert len(calls) == 8, [name for name, _ in calls]
    missing = [name for name, c in calls if "prompt_version" not in {k.arg for k in c.keywords}]
    assert missing == []


def test_q15_property_history_tool_has_its_own_span_with_counts_only(traced):
    run(LEAK, tool_call("get_property_history", {}), SUMMARY, text=TENANT)
    done = [b for b in runs(traced) if b.get("name") == "tool:get_property_history" and b.get("outputs")]
    assert done and done[0]["run_type"] == "tool"
    assert set(done[0]["outputs"]) == {"household_members", "past_repairs"}
    assert all(isinstance(v, int) for v in done[0]["outputs"].values())


# --- Q9: request IDs -----------------------------------------------------------------------------------


def test_q9_request_id_header_log_line_and_trace(traced, tmp_path, caplog):
    from tests.unit.test_assistant import answer, make, signed_in
    from app.store import LocalStore
    from app.users import UserStore
    from app.web import create_app
    from tests.unit.test_web import PROPERTIES, FakeRunner, csrf, triaged_result
    a, _, _ = make(tmp_path, answer())
    users = UserStore(tmp_path / "users.sqlite")
    users.add("anna", "Anna Officer", "officer", "test password 123")
    app = create_app(LocalStore(tmp_path / "cases"), FakeRunner(triaged_result()), PROPERTIES, users,
                     secret_key="test", assistant=a)
    app.config["TESTING"] = True
    c = signed_in(app, "anna")
    with caplog.at_level(logging.INFO):
        r = c.post("/assistant", data={"question": "Damp question", "csrf": csrf(c)},
                   headers={"X-Request-ID": "forged"})
    rid = r.headers["X-Request-ID"]
    assert rid and rid != "forged" and len(rid) == 32
    lines = [json.loads(m) for m in caplog.messages if m.startswith('{"event": "assistant_answer"')]
    assert lines[0]["request_id"] == rid
    root = next(b for b in runs(traced) if b.get("name") == "assistant")
    assert root["extra"]["metadata"]["request_id"] == rid
    assert c.get("/assistant").headers["X-Request-ID"] != rid


# --- Q10: LangSmith down ----------------------------------------------------------------------------------


def test_q10_langsmith_unreachable_case_still_completes(monkeypatch):
    for var in tracing.LANGSMITH_SWITCHES + tracing.ENDPOINT_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("FAULT_INJECT", raising=False)
    tracing.set_tracer(LangSmithTracer(real_client(FakeSession(fail=True)), "p"))
    try:
        r = run(LEAK, tool_call("search_policy", {"query": "contained leak"}), SUMMARY)
        assert r.status == "triaged" and r.decision["priority"] == 3
    finally:
        tracing.set_tracer(NullTracer())


def test_q10_broken_client_object_never_breaks_the_work():
    class Broken:
        def __getattr__(self, name):
            raise RuntimeError("broken client")
    t = LangSmithTracer(Broken(), "p")
    with t.span("x", inputs={"a": 1}) as span:
        result = 2 + 2
        span.end({"r": result})
    assert result == 4


def test_q11_phone_mask_keeps_the_following_space():
    # Seen live in evidence/40: "call me on [PHONE]or [EMAIL]" (the pattern took the space).
    assert mask_text("call me on 07700 900123 or email") == "call me on [PHONE] or email"
    assert mask_text("ring 07700-900-123.") == "ring [PHONE]."


# --- AO: masking gaps found in the 15 Dec review (docs/test-plan.md section AO) --------------------------


@pytest.mark.parametrize("text, expected, gone", [
    ("Mr McDonald reports damp", "Mr [NAME] reports damp", "Donald"),
    ("Mrs O\u2019Brien called", "Mrs [NAME] called", "Brien"),
    ("Mrs. O'Brien-Smith called", "Mrs [NAME] called", "Smith"),
    ("Dr. Al-Hassan visited", "Dr [NAME] visited", "Hassan"),
    ("Mr Fitz-Gerald is the tenant", "Mr [NAME] is the tenant", "Gerald"),
    ("My name is Siobhan O\u2019Neill", "My name is [NAME]", "Neill"),
    ("Ms de Souza called", "Ms [NAME] called", "Souza"),
    ("MRS JONES called", "MRS [NAME] called", "JONES"),
])
def test_ao1_surnames_with_capitals_hyphens_curly_apostrophes_and_particles_are_masked(text, expected, gone):
    masked = mask_text(text)
    assert gone not in masked
    assert masked.replace(".", "") == expected.replace(".", "")


@pytest.mark.parametrize("text, secret", [
    ("key AKIAIOSFODNN7EXAMPLE used", "AKIAIOSFODNN7EXAMPLE"),
    ("lsv2_pt_abcdef1234567890_abcdef12 in the log", "lsv2_pt_abcdef1234567890_abcdef12"),
    ("sk-ant-api03-abcdefgh1234 pasted", "sk-ant-api03-abcdefgh1234"),
    ("password=hunter2 for the portal", "hunter2"),
    ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789", "abcdefghijklmnopqrstuvwxyz0123456789"),
    ("-----BEGIN RSA PRIVATE KEY-----", "RSA PRIVATE KEY"),
])
def test_ao2_secrets_are_masked(text, secret):
    masked = mask_text(text)
    assert secret not in masked and "[SECRET]" in masked


def test_ao3_ordinary_text_and_the_q4_report_are_unchanged_by_the_new_patterns():
    policy = "RHP-8: a contained leak is P3, completed within 5 working days. Phase 2 starts on 30 November 2026."
    assert mask_text(policy) == policy
    q4 = "My name is Sarah Jones, RH-10482, SE1 7PB, 07700 900123, sarah@example.com, black mould"
    assert mask_text(q4) == "My name is [NAME], [PROPERTY], [POSTCODE], [PHONE], [EMAIL], black mould"
