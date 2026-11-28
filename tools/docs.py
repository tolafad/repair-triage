"""Manage ingested documents from the command line (until the Documents page exists).

    $env:AWS_PROFILE = "personal"
    uv run python tools/docs.py upload "kb/Riverside Homes — Responsive Repairs and Hazards Policy.docx"
    uv run python tools/docs.py upload kb/govuk/awaabs-law-phase-1-guidance.pdf
    uv run python tools/docs.py list
    uv run python tools/docs.py correct awaabs-law-phase-1-guidance hazards damp_mould
    uv run python tools/docs.py relabel awaabs-law-phase-1-guidance
    uv run python tools/docs.py history riverside-homes-responsive-repairs-and-hazards-policy
    uv run python tools/docs.py replace <doc_id> <file> | archive <doc_id> | restore <doc_id> | delete <doc_id>

Local registry and files in runs/ (DynamoDB and S3 come with the deployment); vectors
in the S3 Vectors index named in SSM. --user sets who the change is recorded against.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3  # noqa: E402

from app import config  # noqa: E402
from app.bedrock import Bedrock  # noqa: E402
from app.ingest.embed import CachedEmbedder, EmbeddingCache, TitanEmbedder  # noqa: E402
from app.ingest.index import VectorIndex  # noqa: E402
from app.ingest.labels import MULTI  # noqa: E402
from app.ingest.registry import FileStore, Registry  # noqa: E402
from app.ingest.service import DocumentService  # noqa: E402

RUNS = ROOT / "runs"


def service() -> DocumentService:
    ssm = boto3.client("ssm", region_name=config.AWS_REGION)
    param = lambda name: ssm.get_parameter(Name=name)["Parameter"]["Value"]  # noqa: E731
    index = VectorIndex(boto3.client("s3vectors", region_name=config.AWS_REGION),
                        param("/gde-final/vector-bucket"), param("/gde-final/vector-index"))
    embedder = CachedEmbedder(TitanEmbedder(), EmbeddingCache(RUNS / "embeddings.sqlite"))
    return DocumentService(Registry(RUNS / "registry.sqlite"), FileStore(RUNS / "docs"), index, embedder, Bedrock())


def show(result) -> None:
    print(f"{result.outcome.upper()}: {result.message}")
    if result.stats:
        s = result.stats
        print(f"   chunks {s.chunks} | unchanged {s.unchanged} | embedded {s.embedded} | "
              f"cache hits {s.cache_hits} | written {s.written} | deleted {s.deleted}")
    if result.calls and result.calls.calls:
        print(f"   model calls {len(result.calls.calls)}, ${result.calls.total_cost_usd:.4f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default="tola")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("history", "archive", "restore", "delete", "relabel"):
        sub.add_parser(name).add_argument("doc_id")
    sub.add_parser("upload").add_argument("file")
    rp = sub.add_parser("replace"); rp.add_argument("doc_id"); rp.add_argument("file")
    cp = sub.add_parser("correct"); cp.add_argument("doc_id"); cp.add_argument("field"); cp.add_argument("values", nargs="+")
    args = ap.parse_args()

    print(f"AWS account {boto3.client('sts').get_caller_identity()['Account']}")
    svc = service()
    if args.cmd == "list":
        for m in svc.registry.all():
            print(f"{m.doc_id:55} v{m.version} {m.status:9} {m.state:7} chunks {m.chunk_count:4}  "
                  f"{m.labels.category} | {m.labels.awaab_phase} | hazards {m.labels.hazards}")
    elif args.cmd == "history":
        for m in svc.registry.history(args.doc_id):
            print(json.dumps({k: getattr(m, k) for k in ("version", "status", "state", "source", "uploaded_by",
                                                          "uploaded_at", "chunk_count")}))
    elif args.cmd == "upload":
        path = Path(args.file)
        show(svc.upload(path.read_bytes(), path.name, args.user))
    elif args.cmd == "replace":
        path = Path(args.file)
        show(svc.replace(args.doc_id, path.read_bytes(), path.name, args.user))
    elif args.cmd == "correct":
        value = args.values if args.field in MULTI else args.values[0]
        show(svc.correct(args.doc_id, args.field, value, args.user))
    else:
        show(getattr(svc, args.cmd)(args.doc_id, args.user))


if __name__ == "__main__":
    main()
