"""K12: ingest the documents in kb/ into the S3 Vectors index (extract -> label -> chunk -> embed -> sync).

    $env:AWS_PROFILE = "personal"
    uv run python tools/sync_docs.py --out evidence/30-sync-first-run.json
    uv run python tools/sync_docs.py --out evidence/31-sync-second-run.json   # must be all zeros

Run it twice: the second run must embed nothing and write nothing (R6: no duplicates).
Labels: a Haiku call per document, unless --labels-from points to a previous run's JSON
(then the labels are reused and only Titan and S3 Vectors are called).
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3  # noqa: E402

from app import config  # noqa: E402
from app.bedrock import Bedrock, CallLog  # noqa: E402
from app.ingest.chunk import chunk_markdown  # noqa: E402
from app.ingest.embed import CachedEmbedder, EmbeddingCache, TitanEmbedder  # noqa: E402
from app.ingest.extract import extract  # noqa: E402
from app.ingest.index import VectorIndex, sync_document  # noqa: E402
from app.ingest.labels import Labels, label_document  # noqa: E402
from app.ingest.metadata import DocumentMeta, make_doc_id  # noqa: E402

CACHE = ROOT / "runs" / "embeddings.sqlite"


def documents():
    yield from sorted((ROOT / "kb").glob("*.docx"))
    yield from sorted((ROOT / "kb" / "govuk").glob("*.pdf"))


def ssm(name: str) -> str:
    return boto3.client("ssm", region_name=config.AWS_REGION).get_parameter(Name=name)["Parameter"]["Value"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="save per-document results as JSON")
    ap.add_argument("--labels-from", help="reuse labels from a previous sync_docs or label_docs JSON")
    args = ap.parse_args()

    print(f"AWS account {boto3.client('sts').get_caller_identity()['Account']}")
    bucket, index_name = ssm("/gde-final/vector-bucket"), ssm("/gde-final/vector-index")
    index = VectorIndex(boto3.client("s3vectors", region_name=config.AWS_REGION), bucket, index_name)
    titan = TitanEmbedder()
    embedder = CachedEmbedder(titan, EmbeddingCache(CACHE))
    previous = {}
    if args.labels_from:
        previous = {r["file"]: r["meta"]["labels"] for r in json.loads(Path(args.labels_from).read_text(encoding="utf-8"))}
    bedrock, label_cost, results = Bedrock(), 0.0, []

    for path in documents():
        ex = extract(path.read_bytes())
        title = path.stem if ex.file_type == "pdf" else next(
            (l[2:].strip() for l in ex.markdown.splitlines() if l.startswith("# ")), path.stem)
        meta = DocumentMeta(doc_id=make_doc_id(title), title=title, source=path.name,
                            file_type=ex.file_type, content_hash=ex.sha256, uploaded_by="sync_docs")
        if path.name in previous:
            meta = meta.model_copy(update={"labels": Labels(**previous[path.name])})
        else:
            log = CallLog()
            meta = label_document(bedrock, log, meta, ex.markdown)
            label_cost += log.total_cost_usd
        chunks = chunk_markdown(ex.markdown)
        meta = meta.model_copy(update={"chunk_count": len(chunks)})
        stats = sync_document(index, embedder, meta, chunks)
        print(f"{meta.doc_id[:50]:50} chunks {stats.chunks:4} | unchanged {stats.unchanged:4} | "
              f"embedded {stats.embedded:4} | cache hits {stats.cache_hits:4} | written {stats.written:4} | "
              f"deleted {stats.deleted:4}")
        results.append({"file": path.name, "meta": meta.model_dump(), "stats": stats.as_dict()})

    print(f"\nTitan: {titan.calls} calls, {titan.input_tokens} tokens, ${titan.cost_usd:.6f} "
          f"(London price, checked 28 Nov)")
    print(f"Labelling: ${label_cost:.4f}")
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
