"""Keep the S3 Vectors index in step with a document (F1, F9, R6).

Adapted from the class lab's ingestion.sync, rewritten for S3 Vectors:
- vector key = "<doc_id>#<chunk_id>"; chunk_id is the hash of the embedding input, so
  an unchanged chunk keeps its key across versions;
- a key already in the index with the same metadata is left alone (re-ingesting the
  same document writes nothing: no duplicates);
- a key whose metadata changed (labels, status, version) is rewritten with the
  cached vector: no re-embedding;
- keys no longer produced by the document are deleted;
- every vector is computed before the first write, so a failed embedding call leaves
  the index exactly as it was.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from app.ingest.chunk import Chunk
from app.ingest.embed import CachedEmbedder
from app.ingest.metadata import DocumentMeta

MAX_BATCH = 500  # S3 Vectors limit per PutVectors / DeleteVectors call

# Kept on each vector but not filterable (set on the index at creation): filterable
# metadata is limited in size, and these are only read back, never filtered on.
NON_FILTERABLE = ("text", "heading_path", "page", "title", "source", "version")


@dataclass
class SyncStats:
    chunks: int = 0
    unchanged: int = 0
    embedded: int = 0
    cache_hits: int = 0
    written: int = 0
    deleted: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


class VectorIndex:
    def __init__(self, client, bucket: str, index: str, page_size: int = 1000):
        self.client, self.bucket, self.index, self.page_size = client, bucket, index, page_size

    def list_all(self) -> dict[str, dict]:
        """key -> metadata for every vector in the index (the keyword half of hybrid search)."""
        found, token = {}, None
        while True:
            kw = {"vectorBucketName": self.bucket, "indexName": self.index,
                  "maxResults": self.page_size, "returnMetadata": True}
            if token:
                kw["nextToken"] = token
            page = self.client.list_vectors(**kw)
            found.update({v["key"]: v.get("metadata", {}) for v in page.get("vectors", [])})
            token = page.get("nextToken")
            if not token:
                return found

    def list_document(self, doc_id: str) -> dict[str, dict]:
        """key -> metadata for every vector of one document."""
        prefix, found, token = f"{doc_id}#", {}, None
        while True:
            kw = {"vectorBucketName": self.bucket, "indexName": self.index,
                  "maxResults": self.page_size, "returnMetadata": True}
            if token:
                kw["nextToken"] = token
            page = self.client.list_vectors(**kw)
            for v in page.get("vectors", []):
                if v["key"].startswith(prefix):
                    found[v["key"]] = v.get("metadata", {})
            token = page.get("nextToken")
            if not token:
                return found

    def put(self, vectors: list[dict]) -> None:
        for i in range(0, len(vectors), MAX_BATCH):
            self.client.put_vectors(vectorBucketName=self.bucket, indexName=self.index,
                                    vectors=vectors[i:i + MAX_BATCH])

    def delete(self, keys: list[str]) -> None:
        for i in range(0, len(keys), MAX_BATCH):
            self.client.delete_vectors(vectorBucketName=self.bucket, indexName=self.index,
                                       keys=keys[i:i + MAX_BATCH])


def vector_metadata(meta: DocumentMeta, chunk: Chunk, signature: str | None = None) -> dict:
    labels = meta.labels
    md = {
        # filterable
        "doc_id": meta.doc_id,
        "status": meta.status,
        "category": labels.category,
        "awaab_phase": labels.awaab_phase,
        "hazards": list(labels.hazards),
        "topics": list(labels.topics),
        # non-filterable
        "text": chunk.text,
        "heading_path": " > ".join(chunk.heading_path),
        "page": chunk.page,
        "title": meta.title,
        "source": meta.source,
        "version": meta.version,
        # Which embedder made the vector. A different one changes this, so the vector is
        # rewritten from fresh embeddings and two models never share an index (test plan AE1).
        "embedder": signature[:16] if signature else None,
    }
    # S3 Vectors metadata has no null: leave unset values out.
    return {k: v for k, v in md.items() if v is not None and v != []}


def sync_document(index: VectorIndex, embedder: CachedEmbedder, meta: DocumentMeta,
                  chunks: list[Chunk]) -> SyncStats:
    existing = index.list_document(meta.doc_id)
    expected = {f"{meta.doc_id}#{c.chunk_id}": (c, vector_metadata(meta, c, embedder.signature)) for c in chunks}
    stats = SyncStats(chunks=len(chunks))
    embedded0, hits0 = embedder.embedded, embedder.cache_hits

    to_write = []
    for key, (chunk, md) in expected.items():
        if existing.get(key) == md:
            stats.unchanged += 1
            continue
        vector = embedder.embed(chunk.embedding_input)  # from the cache when the text is known
        to_write.append({"key": key, "data": {"float32": vector}, "metadata": md})
    obsolete = [k for k in existing if k not in expected]

    # All embedding is done: now change the index.
    index.put(to_write)
    index.delete(obsolete)
    stats.written, stats.deleted = len(to_write), len(obsolete)
    stats.embedded = embedder.embedded - embedded0
    stats.cache_hits = embedder.cache_hits - hits0
    return stats


def delete_document(index: VectorIndex, doc_id: str) -> int:
    keys = list(index.list_document(doc_id))
    index.delete(keys)
    return len(keys)
