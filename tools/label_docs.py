"""J10: label the documents in kb/ with the real model and compare with docs/labels.md section 3.

    $env:AWS_PROFILE = "personal"
    uv run python tools/label_docs.py                  # prints a comparison
    uv run python tools/label_docs.py --out evidence/29-labels-first-run.json

One Haiku call per document (~4 calls). Nothing is written to AWS.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3  # noqa: E402

from app.bedrock import Bedrock, CallLog  # noqa: E402
from app.ingest.extract import extract  # noqa: E402
from app.ingest.labels import label_document  # noqa: E402
from app.ingest.metadata import DocumentMeta, make_doc_id  # noqa: E402

ALL_HAZARDS = ["damp_mould", "excess_cold", "excess_heat", "falls", "structural_collapse",
               "fire", "electrical", "hygiene"]

# docs/labels.md section 3 (predictions written before this run). Topics are not
# scored: the table only lists the main ones.
EXPECTED = {
    "riverside": {"category": "landlord_policy", "awaab_phase": "all_phases",
                  "hazards": ["damp_mould", "excess_cold", "electrical", "structural_collapse"]},
    "phase-1-guidance": {"category": "legislation_guidance", "awaab_phase": "phase_1", "hazards": ["damp_mould"]},
    "phase-2-guidance": {"category": "legislation_guidance", "awaab_phase": "phase_2", "hazards": ALL_HAZARDS},
    "phase-2-hazards-triage": {"category": "legislation_guidance", "awaab_phase": "phase_2", "hazards": ALL_HAZARDS},
}


def documents():
    yield from sorted((ROOT / "kb").glob("*.docx"))
    yield from sorted((ROOT / "kb" / "govuk").glob("*.pdf"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="save the full results as JSON")
    args = ap.parse_args()

    account = boto3.client("sts").get_caller_identity()["Account"]
    print(f"AWS account {account}")
    bedrock, results, total = Bedrock(), [], 0.0
    for path in documents():
        data = path.read_bytes()
        ex = extract(data)
        title = next((l[2:].strip() for l in ex.markdown.splitlines() if l.startswith("# ")), path.stem)
        if ex.file_type == "pdf":  # PDF headings are section titles; the file name is a better title
            title = path.stem
        meta = DocumentMeta(doc_id=make_doc_id(title), title=title, source=path.name,
                            file_type=ex.file_type, content_hash=ex.sha256, uploaded_by="label_docs")
        log = CallLog()
        meta = label_document(bedrock, log, meta, ex.markdown)
        call = log.calls[0]
        total += call.cost_usd or 0
        key = next(k for k in EXPECTED if k in path.name.lower())
        exp, got = EXPECTED[key], meta.labels.model_dump()
        print(f"\n== {path.name}  ({call.input_tokens} in / {call.output_tokens} out, "
              f"${call.cost_usd:.4f}, {call.latency_ms} ms)")
        for field in ("category", "awaab_phase", "hazards"):
            ok = (set(got[field]) == set(exp[field])) if isinstance(exp[field], list) else got[field] == exp[field]
            print(f"   {'OK  ' if ok else 'DIFF'} {field}: got {got[field]}" + ("" if ok else f"  expected {exp[field]}"))
        print(f"        topics: {got['topics']}")
        print(f"        repair_categories: {got['repair_categories']}")
        for note in meta.processing_log:
            print(f"   note: {note}")
        results.append({"file": path.name, "expected": exp, "meta": meta.model_dump(),
                        "call": {"input_tokens": call.input_tokens, "output_tokens": call.output_tokens,
                                 "cost_usd": call.cost_usd, "latency_ms": call.latency_ms}})
    print(f"\nTotal cost ${total:.4f} for {len(results)} documents")
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
