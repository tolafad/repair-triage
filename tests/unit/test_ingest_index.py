"""Section K of docs/test-plan.md: embeddings, the embedding cache and index sync. No AWS."""
import pytest

from app.ingest.chunk import chunk_markdown
from app.ingest.embed import CachedEmbedder, EmbeddingCache, EmbeddingError, TitanEmbedder
from app.ingest.index import MAX_BATCH, VectorIndex, delete_document, sync_document
from app.ingest.labels import correct_label
from app.ingest.metadata import DocumentMeta
from tests.unit.fakes import FakeTitan, FakeVectors

DIM = 256  # the smallest Titan V2 setting; the app uses 1024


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


# --- AE: embeddings review, 15 Dec (docs/test-plan.md section AE) ----------------------------------------

from botocore.exceptions import ClientError  # noqa: E402


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "InvokeModel")


class FlakyTitan(FakeTitan):
    """Fails the first `failures` calls with `code`, then behaves like FakeTitan."""
    def __init__(self, failures, code="ThrottlingException"):
        super().__init__(DIM)
        self.failures, self.code, self.attempts = failures, code, 0

    def invoke_model(self, **kw):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise _client_error(self.code)
        return super().invoke_model(**kw)


def _sync(tmp_path, model_id="amazon.titan-embed-text-v2:0", store=None):
    store = store or FakeVectors()
    emb = CachedEmbedder(TitanEmbedder(client=FakeTitan(DIM), dimensions=DIM, model_id=model_id),
                         EmbeddingCache(tmp_path / "cache.sqlite"))
    stats = sync_document(VectorIndex(store, "b", "i"), emb, meta(), chunk_markdown(MD))
    return stats, store


def test_ae1_a_different_embedder_rewrites_every_vector(tmp_path):
    first, store = _sync(tmp_path)
    second, _ = _sync(tmp_path, model_id="other-model:1", store=store)
    assert second.written == first.chunks and second.embedded == first.chunks and second.unchanged == 0
    assert len({v["metadata"]["embedder"] for v in store.store.values()}) == 1


def test_ae2_same_embedder_again_writes_nothing(tmp_path):
    first, store = _sync(tmp_path)
    again, _ = _sync(tmp_path, store=store)
    assert (again.written, again.embedded, again.unchanged) == (0, 0, first.chunks)


def test_ae3_throttling_is_retried_with_backoff():
    waits = []
    titan = FlakyTitan(failures=2)
    vector = TitanEmbedder(client=titan, dimensions=DIM, sleep=waits.append).embed("hello")
    assert len(vector) == DIM and titan.attempts == 3 and waits == [2.0, 4.0]


def test_ae4_access_errors_are_not_retried():
    waits = []
    titan = FlakyTitan(failures=5, code="AccessDeniedException")
    with pytest.raises(ClientError):
        TitanEmbedder(client=titan, dimensions=DIM, sleep=waits.append).embed("hello")
    assert titan.attempts == 1 and waits == []


def test_ae5_gives_up_after_the_maximum_attempts():
    waits = []
    titan = FlakyTitan(failures=99)
    with pytest.raises(ClientError):
        TitanEmbedder(client=titan, dimensions=DIM, sleep=waits.append).embed("hello")
    assert titan.attempts == 4 and waits == [2.0, 4.0, 8.0]


def test_aj5_titan_network_timeout_is_retried():
    from botocore.exceptions import ReadTimeoutError

    class TimingOutTitan(FakeTitan):
        def __init__(self):
            super().__init__(DIM)
            self.attempts = 0

        def invoke_model(self, **kw):
            self.attempts += 1
            if self.attempts == 1:
                raise ReadTimeoutError(endpoint_url="https://bedrock")
            return super().invoke_model(**kw)

    waits, titan = [], TimingOutTitan()
    assert len(TitanEmbedder(client=titan, dimensions=DIM, sleep=waits.append).embed("hello")) == DIM
    assert titan.attempts == 2 and waits == [2.0]
