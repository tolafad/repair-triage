"""O12: retrieval smoke test against the real index, baseline vs improved.

    $env:AWS_PROFILE = "personal"
    uv run python tools/check_retrieval.py --out evidence/36-retrieval-smoke.json

Five questions with the document(s) that should be in the final 4 (written 29 Nov before
the first run). A question passes when any kept passage comes from an expected document.
The full evaluation (20+ cases, R5) comes later; this only checks the wiring and filters.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3  # noqa: E402

from app.bedrock import Bedrock, CallLog  # noqa: E402
from app.retrieval import BASELINE, IMPROVED, default_search_factory  # noqa: E402

PHASE_1_DATE = datetime(2026, 11, 16, 10, 0, tzinfo=timezone.utc)
PHASE_2_DATE = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
POLICY = "riverside-homes-responsive-repairs-and-hazards-policy"

QUESTIONS = [
    ("Q1", "How long do we have to investigate a significant damp and mould hazard?", PHASE_1_DATE,
     ["awaabs-law-phase-1-guidance", POLICY]),
    ("Q2", "How long do we have to investigate a significant damp and mould hazard?", PHASE_2_DATE,
     ["awaabs-law-phase-2-guidance", POLICY]),
    ("Q3", "What priority is a contained leak dripping into a bucket?", PHASE_2_DATE, [POLICY]),
    ("Q4", "When is excess cold an emergency hazard for a tenant?", PHASE_2_DATE,
     ["awaabs-law-phase-2-hazards-triage", "awaabs-law-phase-2-guidance"]),
    ("Q5", "Does Awaab's Law apply when the tenant caused the damage?", PHASE_2_DATE,
     ["awaabs-law-phase-2-guidance", POLICY]),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    print(f"AWS account {boto3.client('sts').get_caller_identity()['Account']}")
    bedrock = Bedrock()
    results = []
    for cfg in (BASELINE, IMPROVED):
        factory = default_search_factory(cfg, bedrock)
        passed, cost = 0, 0.0
        print(f"\n== {cfg.name}")
        for qid, question, when, expected in QUESTIONS:
            log = CallLog()
            search = factory(reported_at=when, log=log)
            found = search.search(question)
            docs = [p.uri.split("#")[0] for p in found]
            wrong_phase = [d for d in docs if (when < datetime(2026, 11, 30, tzinfo=timezone.utc)
                                               and "phase-2" in d) or (when >= datetime(2026, 11, 30, tzinfo=timezone.utc)
                                                                       and "phase-1" in d)]
            ok = any(d in expected for d in docs)
            passed += ok
            cost += log.total_cost_usd
            t = search.trace[0]
            print(f"{'PASS' if ok else 'FAIL'} {qid} ({when:%d %b}) kept {docs}"
                  + (f"  WRONG PHASE {wrong_phase}" if wrong_phase else "")
                  + (f"  FALLBACK {t['fallback']}" if t["fallback"] else "")
                  + f"  [{t['ms']}]")
            for p in found:
                print(f"      {p.id} {p.score:.3f} {p.source}{f' p.{p.page}' if p.page else ''}: {p.text[:90]!r}")
            results.append({"config": cfg.name, "id": qid, "question": question, "reported_at": when.isoformat(),
                            "expected": expected, "kept_docs": docs, "pass": ok, "wrong_phase": wrong_phase,
                            "trace": t, "cost_usd": log.total_cost_usd})
        print(f"{cfg.name}: {passed}/{len(QUESTIONS)} passed, rerank cost ${cost:.4f}")
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
