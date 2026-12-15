"""Read-only: compare the live S3 Vectors index with the local registry (runs/). Writes nothing.

    $env:AWS_PROFILE = "personal"
    uv run python tools/check_index.py

For each document: the chunks the registry expects, the vectors live, any missing or extra,
the versions and statuses on the vectors, and how many carry the `embedder` key (test plan AG4).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import collections
import boto3
from app import config
from app.ingest.chunk import chunk_markdown
from app.ingest.index import VectorIndex
from app.ingest.registry import FileStore, Registry

ssm = boto3.client("ssm", region_name=config.AWS_REGION)
p = lambda n: ssm.get_parameter(Name=n)["Parameter"]["Value"]
print("account", boto3.client("sts").get_caller_identity()["Account"])
index = VectorIndex(boto3.client("s3vectors", region_name=config.AWS_REGION), p("/gde-final/vector-bucket"), p("/gde-final/vector-index"))
reg, files = Registry(ROOT / "runs/registry.sqlite"), FileStore(ROOT / "runs/docs")
live = index.list_all()
print("vectors in the live index:", len(live))
by_doc = collections.defaultdict(dict)
for k, md in live.items():
    by_doc[k.split("#")[0]][k] = md
for m in reg.all():
    md = files.read(m.doc_id, m.version, "md")
    expected = {f"{m.doc_id}#{c.chunk_id}" for c in chunk_markdown(md.decode()) } if md else set()
    got = by_doc.pop(m.doc_id, {})
    versions = collections.Counter(v.get("version") for v in got.values())
    statuses = collections.Counter(v.get("status") for v in got.values())
    has_key = sum("embedder" in v for v in got.values())
    print(f"{m.doc_id[:50]:50} registry v{m.version} {m.status} | expected {len(expected)} live {len(got)} "
          f"| missing {len(expected - set(got))} extra {len(set(got) - expected)} | versions {dict(versions)} "
          f"statuses {dict(statuses)} | with embedder key {has_key}")
print("vectors of documents not in the registry:", {k: len(v) for k, v in by_doc.items()})
