"""One triage case, start to finish, through the LangGraph workflow (app/workflow.py).

Used by tools/triage_local.py and later the web app. Every outcome is recorded:
rejected, not_a_repair, needs_review, manual_triage or triaged.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from app import config
from app.agent import PROMPT_VERSION as AGENT_PROMPT
from app.bedrock import Bedrock, CallLog
from app.extraction import PROMPT_VERSION as EXTRACTION_PROMPT
from app.kb import PolicySearch
from app.vision import PROMPT_VERSION as VISION_PROMPT
from app.workflow import build_graph


@dataclass
class CaseResult:
    status: str                       # rejected | not_a_repair | needs_review | manual_triage | triaged
    message: str = ""
    facts: dict | None = None
    photos: list[dict] = field(default_factory=list)
    decision: dict | None = None
    deadlines: dict | None = None
    summary: str | None = None        # after output checks: what the officer reads
    citations: list[dict] = field(default_factory=list)
    questions_for_tenant: list[str] = field(default_factory=list)
    policy_gaps: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    checks: dict | None = None        # issues found, sentences removed, raw summary
    grounding: dict | None = None     # Guardrail grounding/relevance scores for the summary
    agent_tool_calls: list[dict] = field(default_factory=list)
    passages: list[dict] = field(default_factory=list)
    retrieval: list[dict] = field(default_factory=list)   # per search: filter, retrieved, rerank or fallback, kept
    calls: list[dict] = field(default_factory=list)
    total_cost_usd: float = 0.0
    model_id: str = config.MODEL_ID
    prompt_versions: dict = field(default_factory=lambda: {
        "extraction": EXTRACTION_PROMPT, "vision": VISION_PROMPT, "agent": AGENT_PROMPT})


def run_case(bedrock: Bedrock, text: str, property_ref: str, photos: list[tuple[str, bytes]],
             reported_at: datetime, properties: dict[str, dict],
             search_factory: Callable[..., PolicySearch] | None = None, guard=None) -> CaseResult:
    from app.tracing import tracer
    with tracer().span("triage", "chain", inputs={"text": text, "property_ref": property_ref,
                                                  "photos": [{"name": n, "bytes": len(b)} for n, b in photos],
                                                  "reported_at": reported_at.isoformat()}) as span:
        result = _run_case(bedrock, text, property_ref, photos, reported_at, properties, search_factory, guard)
        span.end({"status": result.status, "priority": (result.decision or {}).get("priority"),
                  "review_reasons": result.review_reasons, "calls": len(result.calls),
                  "cost_usd": result.total_cost_usd, "prompt_versions": result.prompt_versions})
        return result


def _run_case(bedrock, text, property_ref, photos, reported_at, properties, search_factory, guard) -> CaseResult:
    log = CallLog()
    graph = build_graph(bedrock, properties, search_factory or (lambda **_: PolicySearch()), guard)
    s = graph.invoke({"text": text, "property_ref": property_ref, "photos": photos,
                      "reported_at": reported_at, "log": log})

    result = CaseResult(status=s.get("status", "needs_review"), message=s.get("message", ""))
    if s.get("facts") is not None:
        result.facts = s["facts"].model_dump()
    if s.get("findings"):
        result.photos = [{"name": p.name, **f.model_dump()} for p, f in zip(s["sub"].photos, s["findings"])]
    if s.get("decision") is not None:
        result.decision = s["decision"].model_dump(mode="json")
        result.review_reasons = list(s["decision"].review_reasons)
    if s.get("deadlines") is not None:
        result.deadlines = s["deadlines"].model_dump(mode="json")
    result.review_reasons += s.get("notes", [])
    if s.get("search") is not None:
        result.passages = [p.as_dict() for p in s["search"].passages.values()]
        result.retrieval = list(getattr(s["search"], "trace", []))   # our index only (not the KB)
    if s.get("agent") is not None:
        a, c = s["agent"], s["check"]
        result.summary = c.summary
        cited = set(c.valid_citations)
        passages = s["search"].passages
        result.citations = [{"id": x.id, "supports": x.supports, "source": passages[x.id].source,
                             "page": passages[x.id].page} for x in a.summary.citations if x.id in cited]
        result.questions_for_tenant = a.summary.questions_for_tenant
        result.policy_gaps = a.summary.policy_gaps
        result.review_reasons += c.issues
        result.checks = {"issues": c.issues, "removed_sentences": c.removed_sentences,
                         "raw_summary": a.summary.summary}
        result.agent_tool_calls = a.tool_calls
        if s.get("grounding") is not None:
            g = s["grounding"]
            result.grounding = {"score": g.score, "relevance": g.relevance,
                                "threshold": g.grounding_threshold, "passed": g.passed}
    result.calls = log.as_dicts()
    result.total_cost_usd = log.total_cost_usd
    return result
