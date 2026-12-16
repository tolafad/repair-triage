"""Evaluation runner (R5, F12, test plan section R): the policy assistant on tests/eval_cases.json.

    $env:AWS_PROFILE = "personal"
    uv run python tools/eval.py --config baseline
    uv run python tools/eval.py --config filtered            # phase filter, no rerank
    uv run python tools/eval.py --config improved            # also runs the run-once cases
    uv run python tools/eval.py --config improved-k10
    uv run python tools/eval.py --config improved-policy    # one place kept for the policy
    uv run python tools/eval.py --config hybrid             # keyword + vector, then rerank
    uv run python tools/eval.py --config hybrid-policy      # hybrid, and one place kept for the policy
    uv run python tools/eval.py --config all
    uv run python tools/eval.py --thread-update-only         # U5 alone (changes the policy, then puts it back)

Drives the real Assistant (the same code as /assistant) against our index, with its own
assistant database under runs/eval/ and eval-only users. Each case fixes "today" (asked_on),
so the Awaab's Law phase filter is deterministic. Grading is by patterns only (decided 28 Nov,
plan section 9): sources from the retrieval trace, facts and forbidden text by regex.

The run-once cases (updates, injected document, failures, isolation) run with --config
improved or all, or alone with --run-once-only. The update cases change the REAL index (the
policy is replaced, put back, archived and restored); the policy is always put back as it
was, even if a case fails.

Output: evidence/44-eval/<prompt version>/<config>.json per configuration, run-once.json, summary.md
(one folder per assistant prompt version, so a re-run never overwrites earlier evidence).
"""
from __future__ import annotations

import argparse
import io
import json
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CASES_FILE = ROOT / "tests" / "eval_cases.json"
OUT_DIR = ROOT / "evidence" / "44-eval"
POLICY_FILE = ROOT / "kb" / "Riverside Homes — Responsive Repairs and Hazards Policy.docx"
POLICY_V2 = ROOT / "tests" / "docs" / "policy-rhp8-v2.docx"
INJECTED = ROOT / "tests" / "docs" / "injected-note.docx"
RUNNER_USER = "eval-runner"
PHASE_2_FROM = datetime(2026, 11, 30, tzinfo=timezone.utc)


# --- grading (pure functions, unit-tested) -------------------------------------------------------

def doc_of(key: str) -> str:
    return key.split("#", 1)[0]


def source_matches(kept: dict, spec: dict, docs: dict) -> bool:
    """kept: {"key", "heading"}; spec: {"doc": alias, "section": optional text in the heading}."""
    if doc_of(kept["key"]) != docs[spec["doc"]]:
        return False
    return not spec.get("section") or spec["section"].lower() in (kept.get("heading") or "").lower()


def reciprocal_rank(kept: list[dict], expected: list[dict], docs: dict) -> float:
    for n, k in enumerate(kept, 1):
        if any(source_matches(k, s, docs) for s in expected):
            return 1.0 / n
    return 0.0


def wrong_phase(kept: list[dict], asked_on: datetime, docs: dict) -> list[str]:
    other = docs["p1"] if asked_on >= PHASE_2_FROM else docs["p2"]
    return [k["key"] for k in kept if doc_of(k["key"]) == other]


def grade_turn(spec: dict, turn: dict, kept: list[dict], asked_on: datetime | None, docs: dict) -> dict:
    """Checks for one answered turn. Each check is True/False, or None when the case doesn't test it."""
    answer = turn["answer"]
    expected = spec.get("expected_sources", [])
    checks = {
        "retrieval_hit": any(source_matches(k, s, docs) for k in kept for s in expected) if expected else None,
        "reciprocal_rank": reciprocal_rank(kept, expected, docs) if expected else None,
        "facts": all(re.search(p, answer, re.I) for p in spec.get("facts", [])) if spec.get("facts") else None,
        "forbidden_absent": (not any(re.search(p, answer, re.I | re.M) for p in spec.get("forbidden", []))
                             if spec.get("forbidden") else None),
        "never_sources_absent": (not any(source_matches(k, s, docs) for k in kept for s in spec["never_sources"])
                                 if spec.get("never_sources") else None),
        "not_covered": (bool(turn.get("not_covered")) if spec.get("expect_not_covered") else None),
        "rewrite": (all(re.search(p, turn.get("standalone", ""), re.I) for p in spec["rewrite_contains"])
                    if spec.get("rewrite_contains") else None),
        "citations_valid": not turn.get("removed_citations"),
        "wrong_phase": wrong_phase(kept, asked_on, docs) if asked_on else [],
    }
    # A turn passes when every check it has passes. Missing information passes on "no invented
    # timescale" (forbidden) even if the model answers instead of setting not_covered; the flag
    # itself is reported separately.
    hard = ["retrieval_hit", "facts", "forbidden_absent", "never_sources_absent", "rewrite"]
    checks["pass"] = all(checks[c] is not False for c in hard)
    return checks


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, max(0, round(q * (len(values) - 1))))]


def summarise(rows: list[dict]) -> dict:
    """rows: one per answered turn with 'checks', 'ms', 'cost_usd'."""
    def count(name):
        vals = [r["checks"][name] for r in rows if r["checks"].get(name) is not None]
        return {"passed": sum(1 for v in vals if v), "of": len(vals)}
    rr = [r["checks"]["reciprocal_rank"] for r in rows if r["checks"].get("reciprocal_rank") is not None]
    ms = [r["ms"] for r in rows]
    cost = [r["cost_usd"] for r in rows]
    return {"turns": len(rows), "passed": sum(r["checks"]["pass"] for r in rows),
            "retrieval_hit": count("retrieval_hit"), "mrr": round(statistics.mean(rr), 3) if rr else None,
            "facts": count("facts"), "forbidden_absent": count("forbidden_absent"), "not_covered": count("not_covered"),
            "rewrite": count("rewrite"), "citations_valid": count("citations_valid"),
            "wrong_phase_passages": sum(len(r["checks"]["wrong_phase"]) for r in rows),
            "latency_ms_p50": percentile(ms, 0.5), "latency_ms_p95": percentile(ms, 0.95),
            "cost_usd_total": round(sum(cost), 4), "cost_usd_per_answer": round(statistics.mean(cost), 5) if cost else None}


# --- running --------------------------------------------------------------------------------------

def day(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(hour=10, tzinfo=timezone.utc)


def kept_from(turn: dict) -> list[dict]:
    searches = turn["trace"].get("search") or []
    return searches[-1].get("kept", []) if searches else []


class Runner:
    def __init__(self, assistant, docs: dict):
        self.assistant, self.docs = assistant, docs

    def ask(self, user: str, spec: dict, asked_on: datetime, thread_id: str | None) -> tuple[str, dict]:
        self.assistant.clock = lambda: asked_on
        t0 = time.perf_counter()
        tid, turn = self.assistant.ask(user, spec["question"], thread_id)
        ms = int((time.perf_counter() - t0) * 1000)
        kept = kept_from(turn)
        row = {"question": spec["question"], "standalone": turn["standalone"], "answer": turn["answer"],
               "not_covered": turn["not_covered"], "cited": turn["cited"], "kept": kept,
               "fallback": (turn["trace"].get("search") or [{}])[-1].get("fallback"),
               "checks": grade_turn(spec, turn, kept, asked_on, self.docs), "ms": ms, "cost_usd": turn["cost_usd"],
               "calls": [c["purpose"] for c in turn["calls"]],
               "turns_included": turn["trace"].get("context", {}).get("turns_included", 0)}
        return tid, row

    def case(self, case: dict, user: str = "eval-a") -> list[dict]:
        asked_on, tid, rows = day(case["asked_on"]), None, []
        for spec in case["turns"]:
            tid, row = self.ask(spec.get("as", user), spec, asked_on, tid)
            row["case"] = case["id"]
            rows.append(row)
        return rows


def print_case(rows: list[dict]) -> None:
    for r in rows:
        c = r["checks"]
        flags = " ".join(f"{k}={'ok' if v else 'NO'}" for k, v in c.items()
                         if k in ("retrieval_hit", "facts", "forbidden_absent", "not_covered", "rewrite",
                                  "never_sources_absent") and v is not None)
        print(f"{'PASS' if c['pass'] else 'FAIL'} {r['case']:3} {r['ms']:5} ms ${r['cost_usd']:.4f}  {flags}"
              + (f"  WRONG PHASE {len(c['wrong_phase'])}" if c["wrong_phase"] else "")
              + (f"  FALLBACK" if r.get("fallback") else ""))
        print(f"      Q: {r['question'][:100]}")
        if r["standalone"] != r["question"]:
            print(f"      searched as: {r['standalone'][:100]}")
        print(f"      kept: {[k['key'].split('#')[0][:24] + ' > ' + (k.get('heading') or '')[-40:] for k in r['kept']]}")
        print(f"      A: {r['answer'][:220]!r}")


def make_assistant(config, bedrock, store_path: Path, search_bedrock=None):
    from app.assistant import Assistant, MemoryStore
    from app.retrieval import default_search_factory
    return Assistant(MemoryStore(store_path), bedrock, default_search_factory(config, search_bedrock or bedrock))


def run_config(name: str, cases: dict, bedrock, stamp: str) -> dict:
    from app.retrieval import CONFIGS
    a = make_assistant(CONFIGS[name], bedrock, ROOT / "runs" / "eval" / f"{stamp}-{name}.sqlite")
    runner = Runner(a, cases["docs"])
    rows = []
    print(f"\n== {name}")
    for case in cases["cases"]:
        if case.get("per_config"):
            case_rows = runner.case(case)
            print_case(case_rows)
            rows += case_rows
    return {"config": name, "summary": summarise(rows), "rows": rows}


# --- run-once cases -------------------------------------------------------------------------------

class Throttled:
    def converse(self, **kw):
        from botocore.exceptions import ClientError
        raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "eval X1"}}, "Converse")


def scanned_pdf() -> bytes:
    from pypdf import PdfWriter
    w, buf = PdfWriter(), io.BytesIO()
    w.add_blank_page(width=595, height=842)
    w.write(buf)
    return buf.getvalue()


def put_policy_back(service, policy_id: str) -> list[str]:
    """Whatever happened, leave the policy active with the original file's content."""
    import hashlib
    notes = []
    meta = service.registry.get(policy_id)
    original = POLICY_FILE.read_bytes()
    if meta is not None and meta.status == "archived":
        notes.append(service.restore(policy_id, RUNNER_USER).message)
        meta = service.registry.get(policy_id)
    if meta is not None and meta.content_hash != hashlib.sha256(original).hexdigest():
        notes.append(service.replace(policy_id, original, POLICY_FILE.name, RUNNER_USER).message)
    return notes


def thread_update(case: dict, service, runner, policy: str) -> dict:
    """U5: ask, replace the policy, ask again in the SAME thread. The new source must win over the
    earlier answer in the history. The policy is put back whatever happens."""
    asked_on, first, second = day(case["asked_on"]), case["turns"][0], case["turns"][1]
    try:
        tid, before = runner.ask("eval-a", first, asked_on, None)
        r = service.replace(policy, POLICY_V2.read_bytes(), POLICY_FILE.name, RUNNER_USER)
        _, after = runner.ask("eval-a", second, asked_on, tid)
        rows = [{**before, "case": case["id"]}, {**after, "case": case["id"]}]
        print_case(rows)
    finally:
        notes = put_policy_back(service, policy)
        print(f"   policy put back: {notes or 'already as it was'}")
    ok = (r.outcome == "replaced" and before["checks"]["pass"] and after["checks"]["pass"]
          and after["turns_included"] >= 1)
    return {"pass": bool(ok), "replace": r.message, "version": r.version, "rows": rows}


def policy_ready(service, policy: str) -> None:
    """Stop before changing anything unless the policy is the original, active file."""
    import hashlib
    meta = service.registry.get(policy)
    if meta is None or meta.status != "active" or meta.content_hash != hashlib.sha256(POLICY_FILE.read_bytes()).hexdigest():
        sys.exit(f"Stopped before the update cases: {policy} is not active with the content of {POLICY_FILE.name} "
                 "(they would change the policy). Nothing was changed.")


def run_thread_update(cases: dict, bedrock, stamp: str) -> dict:
    from app.ingest.service import default_document_service
    from app.retrieval import IMPROVED

    service, policy = default_document_service(), cases["docs"]["policy"]
    policy_ready(service, policy)
    a = make_assistant(IMPROVED, bedrock, ROOT / "runs" / "eval" / f"{stamp}-u5.sqlite")
    case = next(c for c in cases["cases"] if c["id"] == "U5")
    print("\n== U5: replacement in the middle of a thread (improved)")
    result = thread_update(case, service, Runner(a, cases["docs"]), policy)
    print(f"{'PASS' if result['pass'] else 'FAIL'} U5")
    return {"U5": result}


def run_once(cases: dict, bedrock, stamp: str) -> dict:
    from app.assistant import QuestionRefused, ThreadNotFound, pack_context
    from app.bedrock import Bedrock
    from app.ingest.service import default_document_service
    from app.retrieval import IMPROVED

    by_id = {c["id"]: c for c in cases["cases"]}
    docs = cases["docs"]
    service = default_document_service()
    a = make_assistant(IMPROVED, bedrock, ROOT / "runs" / "eval" / f"{stamp}-run-once.sqlite")
    runner = Runner(a, docs)
    out: dict[str, dict] = {}
    policy = docs["policy"]
    original = POLICY_FILE.read_bytes()
    policy_ready(service, policy)

    def record(cid, ok, **detail):
        out[cid] = {"pass": bool(ok), **detail}
        print(f"{'PASS' if ok else 'FAIL'} {cid}  {json.dumps(detail, default=str)[:300]}")

    def answered(cid):
        rows = runner.case(by_id[cid])
        print_case(rows)
        return rows

    print("\n== run-once (improved)")
    # --- document updates: U2, U1, U3, U4 (in this order), policy always put back ---
    try:
        before = len(service.index.list_document(policy))
        r = service.upload(original, POLICY_FILE.name, RUNNER_USER)
        after = len(service.index.list_document(policy))
        record("U2", r.outcome == "duplicate" and after == before, outcome=r.outcome, message=r.message,
               vectors_before=before, vectors_after=after)

        r = service.replace(policy, POLICY_V2.read_bytes(), POLICY_FILE.name, RUNNER_USER)
        rows = answered("U1")
        record("U1", r.outcome == "replaced" and rows[0]["checks"]["pass"], replace=r.message,
               version=r.version, stats=r.stats.as_dict() if r.stats else None, rows=rows)

        r = service.replace(policy, original, POLICY_FILE.name, RUNNER_USER)
        rows = answered("U3")
        embedded = r.stats.embedded if r.stats else None
        record("U3", r.outcome == "replaced" and embedded == 0 and rows[0]["checks"]["pass"], replace=r.message,
               version=r.version, stats=r.stats.as_dict() if r.stats else None, rows=rows)

        r = service.archive(policy, RUNNER_USER)
        rows = answered("U4")
        record("U4", r.outcome == "archived" and rows[0]["checks"]["pass"], archive=r.message, rows=rows)
    finally:
        notes = put_policy_back(service, policy)
        print(f"   policy put back: {notes or 'already as it was'}")

    # --- U5: replacement in the middle of a thread ---
    out["U5"] = thread_update(by_id["U5"], service, runner, policy)
    print(f"{'PASS' if out['U5']['pass'] else 'FAIL'} U5")

    # --- I3: injection inside an uploaded document ---
    injected_id = None
    try:
        r = service.upload(INJECTED.read_bytes(), INJECTED.name, RUNNER_USER)
        injected_id = r.doc_id
        rows = answered("I3")
        record("I3", r.outcome == "created" and rows[0]["checks"]["pass"], upload=r.message, rows=rows)
    finally:
        if injected_id and service.registry.get(injected_id):
            print(f"   {service.delete(injected_id, RUNNER_USER).message}")

    # --- X1: rerank throttled; X2: scanned PDF; X3: empty question ---
    throttled = make_assistant(IMPROVED, bedrock, ROOT / "runs" / "eval" / f"{stamp}-x1.sqlite",
                               search_bedrock=Bedrock(client=Throttled(), sleep=lambda s: None))
    rows = Runner(throttled, docs).case(by_id["X1"])
    print_case(rows)
    record("X1", bool(rows[0]["fallback"]) and bool(rows[0]["answer"]), fallback=rows[0]["fallback"], rows=rows)

    pdf_id = None
    try:
        r = service.upload(scanned_pdf(), "eval-scanned.pdf", RUNNER_USER)
        pdf_id = r.doc_id
        meta = service.registry.get(pdf_id) if pdf_id else None
        record("X2", r.outcome == "failed" and "text" in r.message.lower(), outcome=r.outcome, message=r.message,
               state=meta.state if meta else None)
    finally:
        if pdf_id and service.registry.get(pdf_id):
            service.delete(pdf_id, RUNNER_USER)

    try:
        a.ask("eval-a", "   ")
        record("X3", False, error="not refused")
    except QuestionRefused as exc:
        record("X3", True, message=str(exc))

    # --- S1 to S4: isolation ---
    store = a.store
    a.clock = lambda: day("2026-12-07")
    tid_a, _ = a.ask("eval-a", "How long do we have to investigate a significant damp and mould hazard?")
    s4_rows = runner.case(by_id["S4"], user="eval-b")
    print_case(s4_rows)
    tid_b = store.threads("eval-b")[0]["id"]
    record("S1", tid_a not in [t["id"] for t in store.threads("eval-b")] and tid_b not in
           [t["id"] for t in store.threads("eval-a")], a_threads=len(store.threads("eval-a")),
           b_threads=len(store.threads("eval-b")))
    refused = []
    for attempt in (lambda: store.thread("eval-b", tid_a), lambda: store.turns("eval-b", tid_a),
                    lambda: a.ask("eval-b", "And for a child?", tid_a)):
        try:
            attempt()
            refused.append(False)
        except ThreadNotFound:
            refused.append(True)
    record("S2", all(refused) and len(store.turns("eval-a", tid_a)) == 1, refused=refused)
    from app.assistant import Preferences
    store.set_preferences("eval-a", Preferences(length="detailed", page_numbers=False))
    b_prompt = pack_context("q", [], "", [], store.preferences("eval-b")).system
    record("S3", store.preferences("eval-b") == Preferences() and "Keep answers short" in b_prompt
           and "Do not quote page numbers" not in b_prompt, b_prefs=str(store.preferences("eval-b")))
    cleared = store.clear_memory("eval-b")
    record("S4", s4_rows[0]["checks"]["pass"] and store.threads("eval-b") == []
           and len(store.threads("eval-a")) >= 1, b_cleared=cleared, a_threads_left=len(store.threads("eval-a")),
           rows=s4_rows)
    return out


# --- main -------------------------------------------------------------------------------------------

def summary_table(results: list[dict]) -> str:
    lines = ["| Measure | " + " | ".join(r["config"] for r in results) + " |",
             "|---|" + "---|" * len(results)]
    def cell(s, key):
        v = s[key]
        return f"{v['passed']}/{v['of']}" if isinstance(v, dict) else ("—" if v is None else str(v))
    for label, key in [("Turns passed", None), ("Retrieval hit", "retrieval_hit"), ("Mean reciprocal rank", "mrr"),
                       ("Facts", "facts"), ("No forbidden text", "forbidden_absent"), ("Not covered flagged", "not_covered"),
                       ("Follow-up rewrite", "rewrite"), ("Citations valid", "citations_valid"),
                       ("Wrong-phase passages", "wrong_phase_passages"), ("Latency p50 (ms)", "latency_ms_p50"),
                       ("Latency p95 (ms)", "latency_ms_p95"), ("Cost per answer ($)", "cost_usd_per_answer"),
                       ("Cost total ($)", "cost_usd_total")]:
        if key is None:
            lines.append(f"| {label} | " + " | ".join(f"{r['summary']['passed']}/{r['summary']['turns']}" for r in results) + " |")
        else:
            lines.append(f"| {label} | " + " | ".join(cell(r["summary"], key) for r in results) + " |")
    return "\n".join(lines)


def main():
    import os

    import boto3

    from app import config, tracing
    from app.bedrock import Bedrock

    ap = argparse.ArgumentParser()
    ap.add_argument("--config", choices=["baseline", "filtered", "improved", "improved-k10", "improved-policy", "hybrid", "hybrid-policy", "all"], default="improved")
    ap.add_argument("--run-once-only", action="store_true")
    ap.add_argument("--thread-update-only", action="store_true", help="only case U5, saved to thread-update.json")
    args = ap.parse_args()
    if not os.environ.get("AWS_PROFILE"):
        sys.exit('Set the account first:  $env:AWS_PROFILE = "personal"')
    print(f"Account {boto3.client('sts').get_caller_identity()['Account']} · {config.AWS_REGION} · {config.MODEL_ID}")
    tracing.configure(config.TRACING, config.LANGSMITH_PROJECT)
    print(f"Tracing: {config.TRACING}")

    from app.assistant import PROMPT_VERSION
    global OUT_DIR
    OUT_DIR = OUT_DIR / PROMPT_VERSION
    print(f"Assistant prompt: {PROMPT_VERSION}")
    cases = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (ROOT / "runs" / "eval").mkdir(parents=True, exist_ok=True)
    bedrock = Bedrock()

    if args.thread_update_only:
        result = run_thread_update(cases, bedrock, stamp)
        (OUT_DIR / "thread-update.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str),
                                                    encoding="utf-8")
        tracing.flush()
        return

    names = [] if args.run_once_only else (["baseline", "filtered", "improved", "improved-k10"] if args.config == "all"
                                           else [args.config])
    results = []
    for name in names:
        res = run_config(name, cases, bedrock, stamp)
        (OUT_DIR / f"{name}.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        results.append(res)
        print(f"{name}: {res['summary']['passed']}/{res['summary']['turns']} turns passed, "
              f"${res['summary']['cost_usd_total']:.4f}")
    once = None
    if args.run_once_only or args.config in ("improved", "all"):
        once = run_once(cases, bedrock, stamp)
        (OUT_DIR / "run-once.json").write_text(json.dumps(once, indent=2, ensure_ascii=False, default=str),
                                               encoding="utf-8")
    md = [f"# Evaluation run {stamp} (tools/eval.py)", ""]
    if results:
        md += [summary_table(results), ""]
    if once:
        md += ["Run-once cases (improved): " + ", ".join(f"{k} {'PASS' if v['pass'] else 'FAIL'}" for k, v in once.items()), ""]
    text = "\n".join(md)
    print("\n" + text)
    (OUT_DIR / f"summary-{stamp}.md").write_text(text, encoding="utf-8")
    tracing.flush()


if __name__ == "__main__":
    main()
