"""Section K of docs/test-plan.md: embeddings, the embedding cache and index sync. No AWS."""
import io
import json

import pytest

from app.ingest.chunk import chunk_markdown
from app.ingest.embed import CachedEmbedder, EmbeddingCache, EmbeddingError, TitanEmbedder
from app.ingest.index import MAX_BATCH, VectorIndex, delete_document, sync_document
from app.ingest.labels import correct_label
from app.ingest.metadata import DocumentMeta

DIM = 256  # the smallest Titan V2 setting; the app uses 1024


class FakeTitan:
    """bedrock-runtime invoke_model for Titan V2: a vector derived from the text."""
    def __init__(self, dimensions=DIM, fail_after=None, wrong_length=False):
        self.dimensions, self.fail_after, self.wrong_length = dimensions, fail_after, wrong_length
        self.requests = []

    def invoke_model(self, **kw):
        body = json.loads(kw["body"])
        self.requests.append({**kw, "body": body})
        if self.fail_after is not None and len(self.requests) > self.fail_after:
            raise RuntimeError("Titan unavailable")
        n = body["dimensions"] - (1 if self.wrong_length else 0)
        vec = [float((hash(body["inputText"]) >> i) % 7) for i in range(n)]
        payload = {"embedding": vec, "inputTextTokenCount": len(body["inputText"].split())}
        return {"body": io.BytesIO(json.dumps(payload).encode())}


class FakeVectors:
    """The s3vectors calls we use, in memory."""
    def __init__(self):
        self.store = {}
        self.calls = []

    def put_vectors(self, vectorBucketName, indexName, vectors):
        self.calls.append(("put", len(vectors)))
        assert len(vectors) <= 500
        for v in vectors:
            assert set(v["data"]) == {"float32"}
            self.store[v["key"]] = {"data": v["data"]["float32"], "metadata": v["metadata"]}
        return {}

    def delete_vectors(self, vectorBucketName, indexName, keys):
        self.calls.append(("delete", len(keys)))
        assert len(keys) <= 500
        for k in keys:
            self.store.pop(k, None)
        return {}

    def list_vectors(self, vectorBucketName, indexName, maxResults=1000, nextToken=None, returnMetadata=False):
        keys = sorted(self.store)
        start = int(nextToken or 0)
        page = keys[start:start + maxResults]
        out = {"vectors": [{"key": k, **({"metadata": self.store[k]["metadata"]} if returnMetadata else {})}
                           for k in page]}
        if start + maxResults < len(keys):
            out["nextToken"] = str(start + maxResults)
        return out

    def writes(self):
        return sum(n for op, n in self.calls if op == "put")

    def deletes(self):
        return sum(n for op, n in self.calls if op == "delete")


def embedder(tmp_path, titan=None, dimensions=DIM):
    titan = titan or FakeTitan(dimensions)
    return CachedEmbedder(TitanEmbedder(client=titan, dimensions=dimensions),
                          EmbeddingCache(tmp_path / "cache.sqlite")), titan


def meta(**kw):
    base = dict(doc_id="rhp-policy", title="Policy", source="policy.docx", file_type="docx",
                content_hash="a" * 64, uploaded_by="officer1")
    m = DocumentMeta(**{**base, **kw})
    m = correct_label(m, "category", "landlord_policy")
    m = correct_label(m, "awaab_phase", "all_phases")
    return correct_label(m, "hazards", ["damp_mould"])


MD = "# Policy\n\n## RHP-1\n\nalpha text\n\n## RHP-2\n\nbeta text\n\n## RHP-3\n\ngamma text"


@pytest.fixture
def setup(tmp_path):
    emb, titan = embedder(tmp_path)
    vectors = FakeVectors()
    return emb, titan, vectors, VectorIndex(vectors, "bucket", "index")


# --- K1 to K4: embedding and cache --------------------------------------------------------


def test_k1_titan_request_and_tokens():
    titan = FakeTitan(1024)
    t = TitanEmbedder(client=titan)
    vec = t.embed("damp in bedroom")
    assert len(vec) == 1024
    body = titan.requests[0]["body"]
    assert body == {"inputText": "damp in bedroom", "dimensions": 1024, "normalize": True}
    assert titan.requests[0]["modelId"] == "amazon.titan-embed-text-v2:0"
    assert t.input_tokens == 3 and t.calls == 1


def test_k2_wrong_length_rejected_and_not_cached(tmp_path):
    emb, _ = embedder(tmp_path, FakeTitan(wrong_length=True))
    with pytest.raises(EmbeddingError):
        emb.embed("x")
    assert emb.cache.get(emb.key("x")) is None


def test_k3_cache_hit_avoids_second_call(tmp_path):
    emb, titan = embedder(tmp_path)
    assert emb.embed("same text") == emb.embed("same text")
    assert len(titan.requests) == 1
    assert (emb.embedded, emb.cache_hits) == (1, 1)


def test_k3_cache_survives_reopening(tmp_path):
    emb, _ = embedder(tmp_path)
    emb.embed("kept")
    emb2, titan2 = embedder(tmp_path)
    emb2.embed("kept")
    assert titan2.requests == []


def test_k4_model_signature_in_cache_key(tmp_path):
    small, _ = embedder(tmp_path, dimensions=256)
    small.embed("text")
    large, titan = embedder(tmp_path, FakeTitan(512), dimensions=512)
    large.embed("text")
    assert len(titan.requests) == 1
    assert small.key("text") != large.key("text")


def test_titan_rejects_unsupported_dimensions():
    with pytest.raises(ValueError):
        TitanEmbedder(client=FakeTitan(), dimensions=300)


# --- K5 to K11: sync -----------------------------------------------------------------------


def test_k5_first_sync_writes_every_chunk_with_metadata(setup):
    emb, _, vectors, index = setup
    chunks = chunk_markdown(MD)
    stats = sync_document(index, emb, meta(), chunks)
    assert (stats.embedded, stats.written, stats.deleted, stats.unchanged) == (3, 3, 0, 0)
    key = f"rhp-policy#{chunks[0].chunk_id}"
    stored = vectors.store[key]["metadata"]
    assert stored["doc_id"] == "rhp-policy" and stored["status"] == "active"
    assert stored["awaab_phase"] == "all_phases" and stored["category"] == "landlord_policy"
    assert stored["hazards"] == ["damp_mould"]
    assert stored["text"] == "alpha text"
    assert stored["heading_path"] == "Policy > RHP-1"
    assert stored["title"] == "Policy" and stored["version"] == 1
    assert "page" not in stored  # DOCX: no page


def test_k6_resync_does_nothing(setup):
    emb, titan, vectors, index = setup
    sync_document(index, emb, meta(), chunk_markdown(MD))
    calls = len(vectors.calls)
    stats = sync_document(index, emb, meta(), chunk_markdown(MD))
    assert (stats.embedded, stats.cache_hits, stats.written, stats.deleted, stats.unchanged) == (0, 0, 0, 0, 3)
    assert len(vectors.calls) == calls
    assert len(vectors.store) == 3


def test_k7_one_edited_chunk(setup):
    emb, _, vectors, index = setup
    sync_document(index, emb, meta(), chunk_markdown(MD))
    stats = sync_document(index, emb, meta(), chunk_markdown(MD.replace("beta text", "beta text, edited")))
    assert (stats.embedded, stats.written, stats.deleted, stats.unchanged) == (1, 1, 1, 2)
    assert len(vectors.store) == 3
    assert any(v["metadata"]["text"] == "beta text, edited" for v in vectors.store.values())


def test_k8_metadata_change_rewrites_without_embedding(setup):
    emb, titan, vectors, index = setup
    sync_document(index, emb, meta(), chunk_markdown(MD))
    before = len(titan.requests)
    changed = correct_label(meta(), "awaab_phase", "phase_2")
    stats = sync_document(index, emb, changed, chunk_markdown(MD))
    assert len(titan.requests) == before
    assert (stats.embedded, stats.cache_hits, stats.written, stats.deleted) == (0, 3, 3, 0)
    assert {v["metadata"]["awaab_phase"] for v in vectors.store.values()} == {"phase_2"}


def test_k8_status_change_rewrites_metadata(setup):
    emb, _, vectors, index = setup
    sync_document(index, emb, meta(), chunk_markdown(MD))
    sync_document(index, emb, meta(status="archived"), chunk_markdown(MD))
    assert {v["metadata"]["status"] for v in vectors.store.values()} == {"archived"}


def test_k9_embedding_failure_writes_nothing(tmp_path):
    emb, _ = embedder(tmp_path, FakeTitan(fail_after=1))
    vectors = FakeVectors()
    with pytest.raises(Exception):
        sync_document(VectorIndex(vectors, "b", "i"), emb, meta(), chunk_markdown(MD))
    assert vectors.calls == [] and vectors.store == {}


def test_k9_failure_on_edit_keeps_old_vectors(tmp_path):
    emb, _ = embedder(tmp_path)
    vectors = FakeVectors()
    index = VectorIndex(vectors, "b", "i")
    sync_document(index, emb, meta(), chunk_markdown(MD))
    old = dict(vectors.store)
    broken, _ = embedder(tmp_path, FakeTitan(fail_after=0))
    with pytest.raises(Exception):
        sync_document(index, broken, meta(), chunk_markdown(MD.replace("alpha", "ALPHA")))
    assert vectors.store == old


def test_k10_delete_document_leaves_others(setup):
    emb, _, vectors, index = setup
    sync_document(index, emb, meta(), chunk_markdown(MD))
    sync_document(index, emb, meta(doc_id="other-doc"), chunk_markdown("# Other\n\ndelta"))
    assert delete_document(index, "rhp-policy") == 3
    assert [k.split("#")[0] for k in vectors.store] == ["other-doc"]


def test_k10_doc_id_prefix_does_not_match_longer_id(setup):
    emb, _, vectors, index = setup
    sync_document(index, emb, meta(doc_id="rhp"), chunk_markdown("# A\n\none"))
    sync_document(index, emb, meta(doc_id="rhp-policy"), chunk_markdown("# B\n\ntwo"))
    delete_document(index, "rhp")
    assert all(k.startswith("rhp-policy#") for k in vectors.store)


def test_k11_writes_and_deletes_in_batches(setup):
    emb, _, vectors, index = setup
    md = "\n\n".join(f"# S{i}\n\ntext {i}" for i in range(MAX_BATCH + 20))
    stats = sync_document(index, emb, meta(), chunk_markdown(md))
    assert stats.written == MAX_BATCH + 20
    assert [n for op, n in vectors.calls if op == "put"] == [MAX_BATCH, 20]
    delete_document(index, "rhp-policy")
    assert [n for op, n in vectors.calls if op == "delete"] == [MAX_BATCH, 20]


def test_listing_pages_through_the_index(setup):
    emb, _, vectors, index = setup
    md = "\n\n".join(f"# S{i}\n\ntext {i}" for i in range(30))
    sync_document(index, emb, meta(), chunk_markdown(md))
    index.page_size = 7
    assert len(index.list_document(meta().doc_id)) == 30


def test_template_non_filterable_keys_match_code():
    """infra/vectors.yaml fixes the non-filterable keys at index creation; they must match index.py."""
    import re
    from pathlib import Path

    from app.ingest.embed import DIMENSIONS
    from app.ingest.index import NON_FILTERABLE

    template = (Path(__file__).resolve().parents[2] / "infra" / "vectors.yaml").read_text(encoding="utf-8")
    block = template.split("NonFilterableMetadataKeys:")[1].split("\n\n")[0]
    assert re.findall(r"^\s+- (\w+)$", block, re.M) == list(NON_FILTERABLE)
    assert re.search(r"EmbeddingDimensions:\n(?:.*\n)*?\s+Default: (\d+)", template).group(1) == str(DIMENSIONS)
