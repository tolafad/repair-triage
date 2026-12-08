"""Step 5: the agent writes the reviewer summary, using tools, with citations.

The agent does not decide anything: priority, deadlines, review reasons and
referral come from the rules (step 4) and are passed in as fixed facts. Its job
is to explain them from the policy, cite the passages it used, and say what the
officer still needs to ask. Tool loop on the Converse API:
  search_policy(query)       -> numbered passages from the Knowledge Base
  get_property_history()     -> this case's property only (no ID parameter: the
                                property is bound by the code, so text in the
                                report cannot switch it to another tenant's home)
  submit_summary(...)        -> ends the loop; validated against SubmittedSummary
"""
import json
from dataclasses import dataclass, field

from pydantic import BaseModel, Field, ValidationError

from app.bedrock import Bedrock, CallLog, schema_for
from app.extraction import load_prompt, wrap_report
from app.kb import PolicySearch
from app.tracing import tracer

PROMPT_VERSION = "agent_v2"
MAX_TURNS = 6          # tool rounds before submit_summary is forced
MAX_QUERY_CHARS = 300
MAX_SEARCHES = 3      # N5 on 9 Nov: 6 searches, repeated passages, $0.031 per case


class Citation(BaseModel):
    id: str = Field(description="Passage ID as returned by search_policy, e.g. 'S2'.")
    supports: str = Field(description="The statement in the summary this passage supports, in a few words.")


class SubmittedSummary(BaseModel):
    summary: str = Field(description="3 to 6 sentences for the repairs officer. Cite passages inline as [S1], [S2]. "
                                     "No priority, date or timescale other than those in <decision>.")
    citations: list[Citation] = Field(default_factory=list,
                                      description="Every passage cited in the summary, with what it supports.")
    questions_for_tenant: list[str] = Field(default_factory=list,
                                            description="Questions the officer should ask the tenant, from the missing information and review reasons.")
    policy_gaps: list[str] = Field(default_factory=list,
                                   description="Anything the officer needs that the retrieved policy does not cover. Empty if none.")


TOOLS = [
    {"toolSpec": {
        "name": "search_policy",
        "description": "Search the Riverside Homes repairs policy and GOV.UK Awaab's Law guidance. "
                       "Returns numbered passages [S1], [S2] ... with their source.",
        "inputSchema": {"json": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What to look up, in plain words, e.g. "
                                                       "'response time for a contained leak'."}},
            "required": ["query"]}}}},
    {"toolSpec": {
        "name": "get_property_history",
        "description": "The household (roles and ages) and past repairs for the property in this report. "
                       "Takes no arguments: it always returns this case's property.",
        "inputSchema": {"json": {"type": "object", "properties": {}}}}},
    {"toolSpec": {
        "name": "submit_summary",
        "description": "Submit the finished reviewer summary. Call once, at the end.",
        "inputSchema": {"json": schema_for(SubmittedSummary)}}},
]


class AgentFailed(Exception):
    pass


@dataclass
class AgentResult:
    summary: SubmittedSummary
    turns: int
    tool_calls: list[dict] = field(default_factory=list)
    search_failed: bool = False      # the Knowledge Base could not be searched (test E14)


SEARCH_UNAVAILABLE = ("Policy search is unavailable right now. Do not state any policy, duty or timescale "
                      "from your own knowledge: say that the policy could not be checked, and explain only "
                      "the decision you were given.")


def describe_decision(decision: dict, deadlines: dict | None, reported_at) -> str:
    """The fixed facts the agent explains, in the exact wording it may reuse."""
    from app.checks import decision_wording   # local import: checks imports nothing from here
    return json.dumps(decision_wording(decision, deadlines, reported_at), indent=1)


def _passage_text(passages) -> str:
    if not passages:
        return "No passages found for that query."
    out = []
    for p in passages:
        page = f", page {p.page}" if p.page else ""
        out.append(f"[{p.id}] ({p.source}{page})\n{p.text}")
    return "\n\n".join(out)


def write_summary(bedrock: Bedrock, log: CallLog, search: PolicySearch, property_record: dict,
                  report_text: str, facts: dict, photos: list[dict], decision: dict,
                  deadlines: dict | None, reported_at) -> AgentResult:
    user = (f"{wrap_report(report_text)}\n\n<facts>\n{json.dumps(facts, indent=1)}\n</facts>\n\n"
            f"<photo_findings>\n{json.dumps(photos, indent=1)}\n</photo_findings>\n\n"
            f"<decision>\n{describe_decision(decision, deadlines, reported_at)}\n</decision>\n\n"
            "Research the policy, then submit the reviewer summary.")
    messages = [{"role": "user", "content": [{"text": user}]}]
    system = load_prompt(PROMPT_VERSION)
    calls: list[dict] = []
    search_failed = False

    for turn in range(1, MAX_TURNS + 1):
        last = turn == MAX_TURNS
        choice = {"tool": {"name": "submit_summary"}} if last else {"any": {}}
        response = bedrock.converse(f"agent:{turn}", log, messages, system=system, prompt_version=PROMPT_VERSION,
                                    tool_config={"tools": TOOLS, "toolChoice": choice}, max_tokens=1500)
        content = response["output"]["message"]["content"]
        messages.append({"role": "assistant", "content": content})
        uses = [b["toolUse"] for b in content if "toolUse" in b]
        if not uses:
            raise AgentFailed(f"Turn {turn}: the model did not call a tool")

        submit = next((u for u in uses if u["name"] == "submit_summary"), None)
        if submit:
            try:
                summary = SubmittedSummary.model_validate(submit["input"])
            except ValidationError as err:
                # E12b in full run 2 (9 Nov): a malformed submit_summary cost the whole summary.
                # Send the errors back once as a tool error and let the model correct itself.
                errors = "; ".join(f"{'.'.join(str(x) for x in e['loc']) or 'input'}: {e['msg']}"
                                   for e in err.errors()[:5])
                calls.append({"turn": turn, "tool": "submit_summary", "error": errors})
                if last or sum(c.get("tool") == "submit_summary" for c in calls) > 1:
                    raise AgentFailed(f"submit_summary did not match the schema: {errors}") from err
                messages.append({"role": "user", "content": [
                    {"toolResult": {"toolUseId": u["toolUseId"], "status": "error" if u is submit else "success",
                                    "content": [{"text": (f"submit_summary did not match the schema: {errors}. "
                                                          "Call submit_summary again with valid input.")
                                                 if u is submit else "Not run: fix submit_summary first."}]}}
                    for u in uses]})
                continue
            calls.append({"turn": turn, "tool": "submit_summary"})
            return AgentResult(summary, turn, calls, search_failed)

        results = []
        for use in uses:
            name, args = use["name"], use.get("input") or {}
            if name == "search_policy":
                query = str(args.get("query", ""))[:MAX_QUERY_CHARS]
                if sum(c["tool"] == "search_policy" for c in calls) >= MAX_SEARCHES:
                    text = (f"Search limit reached ({MAX_SEARCHES}). Use the passages you already have "
                            "and submit the summary.")
                    calls.append({"turn": turn, "tool": name, "query": query, "passages": [], "refused": True})
                else:
                    try:
                        found = search.search(query)
                    except Exception as err:  # noqa: BLE001 - E14: a KB outage must not lose the case
                        search_failed = True
                        text = SEARCH_UNAVAILABLE
                        calls.append({"turn": turn, "tool": name, "query": query, "passages": [],
                                      "error": type(err).__name__})
                    else:
                        text = _passage_text(found)
                        calls.append({"turn": turn, "tool": name, "query": query,
                                      "passages": [p.id for p in found]})
            elif name == "get_property_history":
                with tracer().span("tool:get_property_history", "tool") as span:   # R4: counts only
                    text = json.dumps({k: property_record.get(k) for k in ("home", "household", "repairs")}, indent=1)
                    span.end({"household_members": len(property_record.get("household") or []),
                              "past_repairs": len(property_record.get("repairs") or [])})
                calls.append({"turn": turn, "tool": name})
            else:
                text = f"Unknown tool '{name}'."
                calls.append({"turn": turn, "tool": name, "error": "unknown tool"})
            results.append({"toolResult": {"toolUseId": use["toolUseId"], "content": [{"text": text}]}})
        messages.append({"role": "user", "content": results})

    raise AgentFailed(f"No summary after {MAX_TURNS} turns")
