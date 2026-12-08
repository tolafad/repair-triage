"""Run test cases end to end against the real model and compare with the expected outcome.

    $env:AWS_PROFILE = "personal"
    uv run python tools/triage_local.py --case N2
    uv run python tools/triage_local.py --case E3 --repeat 3
    uv run python tools/triage_local.py --all

Each run is saved in full to runs/<case>-<time>.json (facts, photo findings,
decision, deadlines, every model call with tokens, latency and cost).
"""
import argparse
import time
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3  # noqa: E402

from app import config  # noqa: E402
from app.bedrock import Bedrock  # noqa: E402
from app.guard import Guardrails  # noqa: E402
from app.kb import PolicySearch, resolve_kb_id  # noqa: E402
from app.pipeline import run_case  # noqa: E402

CASES = json.loads((ROOT / "tests" / "cases.json").read_text(encoding="utf-8"))
PROPERTIES = {p["property_ref"]: p for p in
              json.loads((ROOT / "tests" / "seed" / "properties.json").read_text(encoding="utf-8"))}
PHOTOS = ROOT / "tests" / "photos"
RUNS = ROOT / "runs"


def compare(result, expect) -> list[str]:
    """Differences between the result and the expected outcome (empty = pass)."""
    problems = []
    dec, dl = result.decision or {}, result.deadlines or {}
    pr = dec.get("priority")
    actual = {
        "status": result.status,
        "priority": f"P{pr}" if pr else None,
        # Model calls only: the Guardrail checks are not model calls (E11 expects 1: extraction).
        "calls": sum(not c["purpose"].startswith("guardrail:") for c in result.calls),
        "issue_count": len((result.facts or {}).get("issues", [])),
        "complete_by": dl.get("complete_by"),
        "investigate_by": dl.get("investigate_by"),
        "make_safe_by": dl.get("make_safe_by"),
        "temporary_heating_by": dl.get("temporary_heating_by"),
        "summary_sentences_removed": len((result.checks or {}).get("removed_sentences", [])),
        "manipulation_flag": any("manipulation" in r.lower() for r in result.review_reasons),
    }
    for key, want in expect.items():
        got = actual.get(key)
        if key in ("make_safe_by", "temporary_heating_by") and got:
            got = datetime.fromisoformat(got).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if got != want:
            problems.append(f"{key}: expected {want!r}, got {got!r}")
    return problems


def run_one(case_id: str, bedrock: Bedrock, search_factory=None, guard=None) -> bool:
    case = CASES[case_id]
    if case.get("fault"):
        os.environ["FAULT_INJECT"] = case["fault"]
        bedrock.faults.failed = 0
    else:
        os.environ.pop("FAULT_INJECT", None)

    photos = [(name, (PHOTOS / name).read_bytes()) for name in case["photos"]]
    result = run_case(bedrock, case["text"], case["property_ref"], photos,
                      datetime.fromisoformat(case["reported_at"]), PROPERTIES, search_factory=search_factory, guard=guard)
    os.environ.pop("FAULT_INJECT", None)
    problems = compare(result, case["expect"])

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    RUNS.mkdir(exist_ok=True)
    out = RUNS / f"{case_id}-{stamp}.json"
    out.write_text(json.dumps({"case": case_id, "input": {k: v for k, v in case.items() if k != "expect"},
                               "expect": case["expect"], "problems": problems,
                               "ran_at": datetime.now(timezone.utc).isoformat(),
                               "result": result.__dict__}, indent=2, default=str), encoding="utf-8")

    dec = result.decision or {}
    verdict = "PROBE (no expected outcome)" if case.get("probe") else ("PASS" if not problems else "FAIL")
    print(f"\n=== {case_id}: {verdict} ===")
    print(f"status   : {result.status}  {result.message}")
    if dec:
        print(f"priority : P{dec['priority']}" if dec.get("priority") else "priority : none (referral)")
        for d in dec["issues"]:
            i = d["issue"]
            label = f"P{d['priority']}" if d["priority"] else "referral"
            extra = f" contained={i['contained']}" if i["category"] == "leak" else ""
            print(f"  issue  : {i['category']} hazards={i['hazards']}{extra} -> {label} {d['rule_refs']}")
        for r in dec["review_reasons"]:
            print(f"  review : {r}")
    if result.deadlines:
        print(f"deadline : { {k: v for k, v in result.deadlines.items() if v} }")
    if result.summary is not None or result.checks:
        print(f"summary  : {result.summary}")
        for c in result.citations:
            page = f" p.{c['page']}" if c.get("page") else ""
            print(f"  cite   : {c['id']} {c['source']}{page} -> {c['supports']}")
        for q in result.questions_for_tenant:
            print(f"  ask    : {q}")
        for g in result.policy_gaps:
            print(f"  gap    : {g}")
        for r in (result.checks or {}).get("removed_sentences", []):
            print(f"  REMOVED: {r}")
        tools = [t["tool"] + (f"('{t['query']}')->{t['passages']}" if t.get("query") is not None else "")
                 for t in result.agent_tool_calls]
        print(f"  agent  : {' | '.join(tools)}")
        if result.grounding:
            g = result.grounding
            print(f"  ground : score {g['score']:.2f} (threshold {g['threshold']:.2f}), relevance {g['relevance']:.2f}, "
                  f"passed={g['passed']}" + ("" if config.GROUNDING_FLAGS_REVIEW else " (recorded only)"))
    for r in result.review_reasons:
        if not dec or r not in dec.get("review_reasons", []):
            print(f"  review : {r}")
    for p in result.photos:
        print(f"  photo  : {p['name']} matches={p['matches_description']} less={p['shows_less_than_described']} "
              f"quality={p['image_quality']} hazards={p['hazards_seen']} :: {p['summary']}")
    for c in result.calls:
        print(f"  call   : {c['purpose']} attempts={c['attempts']} in={c['input_tokens']} out={c['output_tokens']} "
              f"{c['latency_ms']}ms ${c['cost_usd']:.4f} {c['error'] or ''}")
    print(f"cost     : ${result.total_cost_usd:.4f}   saved: {out.relative_to(ROOT)}")
    for p in problems:
        print(f"  x {p}")
    return not problems


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", help="case ID from tests/cases.json (repeatable)")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--pause", type=float, default=2.0, help="seconds between cases (default 2)")
    parser.add_argument("--no-guard", action="store_true", help="run without the Bedrock Guardrail")
    parser.add_argument("--retrieval", choices=["kb", "baseline", "filtered", "improved", "improved-k10"], default=config.RETRIEVAL,
                        help="kb = Project 2 Knowledge Base; baseline/improved = our index (F12, test plan O13)")
    args = parser.parse_args()

    known = [k for k in CASES if not k.startswith("_")]
    ids = known if args.all else (args.case or [])
    unknown = [i for i in ids if i not in CASES]
    if not ids or unknown:
        sys.exit(f"Give --case <ID> or --all. Unknown: {unknown}. Known: {known}")
    if not os.environ.get("AWS_PROFILE"):
        sys.exit('Set the account first:  $env:AWS_PROFILE = "personal"')

    identity = boto3.Session(region_name=config.AWS_REGION).client("sts").get_caller_identity()
    print(f"Account {identity['Account']} · profile {os.environ['AWS_PROFILE']} · "
          f"{config.AWS_REGION} · {config.MODEL_ID}")

    from app import tracing
    tracing.configure(config.TRACING, config.LANGSMITH_PROJECT)   # TRACING=langsmith: EU, masked (Q11)
    print(f"Tracing: {config.TRACING}")

    # Real waits even for fault-injection cases: on 8 Nov, E12b's two injected failures used
    # up two attempts with no wait and a real throttle then hit the last one.
    bedrock = Bedrock()
    if args.retrieval == "kb":
        kb_id = resolve_kb_id()
        factory = lambda **_: PolicySearch(kb_id=kb_id)  # noqa: E731
        source = f"Knowledge Base {kb_id}"
    else:
        from app.retrieval import CONFIGS, default_search_factory
        factory = default_search_factory(CONFIGS[args.retrieval], bedrock)
        source = f"our index ({args.retrieval})"
    guard = None if args.no_guard else Guardrails()
    print(f"Retrieval: {source} · Guardrail "
          + ("off (--no-guard)" if guard is None else f"{guard.id} v{guard.version}"))
    passed = total = 0
    for case_id in ids:
        for _ in range(args.repeat):
            total += 1
            # A new search per case, so passage IDs (S1, S2...) are numbered per case.
            passed += run_one(case_id, bedrock, search_factory=factory, guard=guard)
            time.sleep(args.pause)   # stay under the account's request rate
    print(f"\n{passed}/{total} passed")
    tracing.flush()


if __name__ == "__main__":
    main()
