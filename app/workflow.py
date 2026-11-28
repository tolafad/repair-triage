"""The triage workflow as a LangGraph graph (decision D7).

    validate -> guard -> extract -> photos -> rules -> agent -> check
                 |          |
                 +-> END    +-> END (not a repair / AI unavailable / unusable answer)
    (validate -> END when rejected)

Nodes call the app's own modules (bedrock.py, rules, kb.py), not LangChain models.
The per-case record is the CallLog plus the state below, stored with the case in our own
account (D13). With TRACING=langsmith, each node is also a LangSmith EU span, masked
(app/tracing.py, F3).
"""
import json
from datetime import datetime
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from app import config
from app.agent import AgentFailed, describe_decision, write_summary
from app.bedrock import Bedrock, BedrockError, CallLog
from app.checks import check_summary
from app.extraction import ExtractionFailed, extract_report
from app.kb import PolicySearch
from app.rules.deadlines import calculate_deadlines
from app.rules.priority import decide_priority, vulnerabilities_from_household
from app.validation import ValidationError, validate_submission
from app.vision import PhotoAnalysisFailed, analyse_photo


class TriageState(TypedDict, total=False):
    # inputs
    text: str
    property_ref: str
    photos: list[tuple[str, bytes]]
    reported_at: datetime
    # produced along the way
    log: CallLog
    sub: Any
    facts: Any
    findings: list
    decision: Any
    deadlines: Any
    agent: Any
    check: Any
    grounding: Any
    search: Any
    notes: list[str]          # non-fatal problems (e.g. summary unavailable)
    status: str               # set when the case ends early, or by the final node
    message: str


def build_graph(bedrock: Bedrock, properties: dict[str, dict], search_factory: Callable[..., PolicySearch],
                guard=None):
    """guard: an app.guard.Guardrails (or a stand-in with the same two methods), or None to skip."""

    def validate(state: TriageState) -> TriageState:
        try:
            sub = validate_submission(state["text"], state["property_ref"], state["photos"], set(properties))
            return {"sub": sub, "notes": []}
        except ValidationError as err:
            return {"status": "rejected", "message": str(err)}

    def guard_node(state: TriageState) -> TriageState:
        if guard is None:
            return {}
        reason = guard.check_input(state["sub"].text, state["log"])
        return {"notes": state["notes"] + [reason]} if reason else {}

    def extract(state: TriageState) -> TriageState:
        try:
            facts = extract_report(bedrock, state["log"], state["sub"].text)
        except BedrockError as err:
            return {"status": "manual_triage", "message": f"The AI service was unavailable ({err}). "
                                                          "This report needs manual triage."}
        except ExtractionFailed as err:
            return {"status": "needs_review", "message": f"The AI answer could not be used: {err}"}
        if not facts.is_repair_report:
            return {"facts": facts, "status": "not_a_repair",
                    "message": "This doesn't look like a repair report: " + (facts.not_repair_reason or "")}
        return {"facts": facts}

    def photos(state: TriageState) -> TriageState:
        try:
            return {"findings": [analyse_photo(bedrock, state["log"], p, state["sub"].text)
                                 for p in state["sub"].photos]}
        except BedrockError as err:
            return {"status": "manual_triage", "message": f"The AI service was unavailable ({err}). "
                                                          "This report needs manual triage."}
        except PhotoAnalysisFailed as err:
            return {"status": "needs_review", "message": f"A photo could not be analysed: {err}"}

    def rules(state: TriageState) -> TriageState:
        record = properties[state["sub"].property_ref]
        on_record = vulnerabilities_from_household(record.get("household", []))
        decision = decide_priority(state["facts"], state["reported_at"], on_record, state["findings"])
        deadlines = (calculate_deadlines(decision.priority, state["reported_at"], decision.temporary_heating)
                     if decision.priority else None)
        return {"decision": decision, "deadlines": deadlines}

    def agent(state: TriageState) -> TriageState:
        # From here the priority is already decided, so a failure costs the summary, not the case.
        # The report date picks the Awaab's Law phase for the retrieval filter (F11); the log
        # collects the rerank calls with the case's other model calls (cost, trace).
        search = search_factory(reported_at=state["reported_at"], log=state["log"])
        try:
            result = write_summary(
                bedrock, state["log"], search, properties[state["sub"].property_ref], state["sub"].text,
                state["facts"].model_dump(), [{"name": p.name, **f.model_dump()}
                                              for p, f in zip(state["sub"].photos, state["findings"])],
                state["decision"].model_dump(mode="json"),
                state["deadlines"].model_dump(mode="json") if state["deadlines"] else None,
                state["reported_at"])
            return {"agent": result, "search": search}
        except (AgentFailed, BedrockError) as err:
            return {"search": search,
                    "notes": state["notes"] + [f"AI summary unavailable ({err}): review the case from the facts below"]}

    def check(state: TriageState) -> TriageState:
        decision = state["decision"]
        if state.get("agent") is None:
            return {"status": "needs_review"}
        s = state["agent"].summary
        result = check_summary(s.summary, [c.id for c in s.citations], set(state["search"].passages),
                               decision.model_dump(mode="json"),
                               state["deadlines"].model_dump(mode="json") if state["deadlines"] else None,
                               state["reported_at"])
        grounding = None
        if guard is not None and result.summary:
            # The summary is judged against everything the agent was given: the passages, the
            # tenant's words, the extracted facts, the photo findings, the property record and
            # the decision in the same words the agent was told to reuse. Full run 2 (9 Nov) gave
            # only passages and JSON, so correct sentences about dates, photos and the household
            # scored as unsupported (24 of 26 cases flagged).
            record = properties[state["sub"].property_ref]
            photo_text = [f"Photo {p.name}: {f.model_dump_json()}"
                          for p, f in zip(state["sub"].photos, state.get("findings") or [])]
            sources = "\n\n".join(
                [f"[{p.id}] {p.source}: {p.text}" for p in state["search"].passages.values()]
                + [f"Tenant's report: {state['sub'].text}",
                   f"Report facts: {state['facts'].model_dump_json()}",
                   *photo_text,
                   "Property record: " + json.dumps({k: record.get(k) for k in ("home", "household", "repairs")}),
                   "Decision (set by the rules): " + describe_decision(
                       decision.model_dump(mode="json"),
                       state["deadlines"].model_dump(mode="json") if state["deadlines"] else None,
                       state["reported_at"])])
            reason, grounding = guard.check_grounding(result.summary, sources, state["log"])
            if reason and config.GROUNDING_FLAGS_REVIEW:
                result.issues.append(reason)
        if state["agent"].search_failed:
            result.issues.append("Policy sources unavailable (the Knowledge Base search failed): nothing in the "
                                 "summary was checked against the policy; check the policy directly")
        review = decision.review_reasons or result.issues or state["notes"]
        return {"check": result, "grounding": grounding, "status": "needs_review" if review else "triaged"}

    def stop_if_done(state: TriageState) -> str:
        return END if state.get("status") else "next"

    g = StateGraph(TriageState)
    for name, fn in [("validate", validate), ("guard", guard_node), ("extract", extract), ("photos", photos),
                     ("rules", rules), ("agent", agent), ("check", check)]:
        g.add_node(name, fn)
    g.add_edge(START, "validate")
    g.add_conditional_edges("validate", stop_if_done, {"next": "guard", END: END})
    g.add_edge("guard", "extract")
    g.add_conditional_edges("extract", stop_if_done, {"next": "photos", END: END})
    g.add_conditional_edges("photos", stop_if_done, {"next": "rules", END: END})
    g.add_edge("rules", "agent")
    g.add_edge("agent", "check")
    g.add_edge("check", END)
    return g.compile()
