"""Section L of docs/test-plan.md: the document registry and update flows. No AWS."""
import pytest

from app.bedrock import Bedrock
from app.ingest.embed import CachedEmbedder, EmbeddingCache, TitanEmbedder
from app.ingest.index import VectorIndex
from app.ingest.labels import TOOL_NAME
from app.ingest.registry import FileStore, Registry
from app.ingest.service import DocumentService
from tests.unit.fakes import FakeTitan, FakeVectors, tool_call
from tests.unit.test_ingest_extract import blank_pdf, make_docx, para

LABELS = {"category": "landlord_policy", "awaab_phase": "phase_1", "hazards": ["damp_mould", "fire"],
          "topics": ["timescales"], "repair_categories": ["damp_mould"]}


class LabelClient:
    """Bedrock Converse that always answers with the same labels, counting calls."""
    def __init__(self, labels=LABELS):
        self.labels, self.calls = labels, 0

    def converse(self, **kw):
        self.calls += 1
        return tool_call(TOOL_NAME, self.labels)


def policy(rhp6="Black mould over 1m2 is P2.", extra=""):
    return make_docx(
        para("Riverside Policy", "Heading1")
        + para("RHP-1 Purpose", "Heading2") + para("We triage repair reports.")
        + para("RHP-6 Damp and mould", "Heading2") + para(rhp6)
        + para("RHP-8 Water leaks", "Heading2") + para("A contained leak is P3." + extra)
    )


class World:
    def __init__(self, tmp_path, titan=None):
        self.titan = titan or FakeTitan()
        self.vectors = FakeVectors()
        self.llm = LabelClient()
        self.embedder = CachedEmbedder(TitanEmbedder(client=self.titan, dimensions=256),
                                       EmbeddingCache(tmp_path / "cache.sqlite"))
        self.registry = Registry(tmp_path / "registry.sqlite")
        self.files = FileStore(tmp_path / "docs")
        self.service = DocumentService(self.registry, self.files, VectorIndex(self.vectors, "b", "i"),
                                       self.embedder, Bedrock(client=self.llm, sleep=lambda s: None))

    def vectors_of(self, doc_id):
        return {k: v for k, v in self.vectors.store.items() if k.startswith(doc_id + "#")}


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


# --- L1 to L3: uploads -------------------------------------------------------------------


def test_l1_new_upload(w):
    r = w.service.upload(policy(), "policy.docx", "officer1")
    assert r.outcome == "created" and r.doc_id == "riverside-policy" and r.version == 1
    m = w.registry.get("riverside-policy")
    assert (m.status, m.state, m.version, m.chunk_count) == ("active", "ready", 1, 3)
    assert m.labels.category == "landlord_policy" and m.uploaded_by == "officer1"
    assert len(w.vectors_of("riverside-policy")) == 3
    assert w.files.read("riverside-policy", 1, "raw") == policy()
    assert w.files.read("riverside-policy", 1, "md").decode().startswith("# Riverside Policy")
    assert b'"doc_id": "riverside-policy"' in w.files.read("riverside-policy", 1, "meta")


def test_l2_same_file_again_is_a_duplicate(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    llm, titan, writes = w.llm.calls, len(w.titan.requests), w.vectors.writes()
    r = w.service.upload(policy(), "renamed copy.docx", "officer2")
    assert r.outcome == "duplicate" and r.doc_id == "riverside-policy"
    assert "riverside-policy" in r.message and "v1" in r.message
    assert (w.llm.calls, len(w.titan.requests), w.vectors.writes()) == (llm, titan, writes)
    assert len(w.registry.history("riverside-policy")) == 1


def test_l3_same_title_different_content_gets_new_id(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    r = w.service.upload(policy(rhp6="Different text."), "policy v2.docx", "officer1")
    assert r.outcome == "created" and r.doc_id == "riverside-policy-2"
    assert "replace" in r.message.lower()
    assert w.registry.get("riverside-policy").version == 1


# --- L4 to L6: replacement ---------------------------------------------------------------------


def test_l4_replace_reembeds_only_changed_section(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    before = set(w.vectors_of("riverside-policy"))
    titan = len(w.titan.requests)
    r = w.service.replace("riverside-policy", policy(rhp6="Black mould over 1m2 is P1."), "policy.docx", "officer2")
    assert r.outcome == "replaced" and r.version == 2
    # 1 new chunk embedded; the 2 unchanged chunks are rewritten from the cache only
    # because their metadata now says version 2 (no Titan call for them).
    assert (r.stats.embedded, r.stats.cache_hits, r.stats.written, r.stats.deleted) == (1, 2, 3, 1)
    assert len(w.titan.requests) == titan + 1
    after = set(w.vectors_of("riverside-policy"))
    assert len(after) == 3 and len(after & before) == 2
    texts = [v["metadata"]["text"] for v in w.vectors_of("riverside-policy").values()]
    assert "Black mould over 1m2 is P1." in texts and "Black mould over 1m2 is P2." not in texts
    hist = w.registry.history("riverside-policy")
    assert [(m.version, m.status) for m in hist] == [(1, "superseded"), (2, "active")]
    assert {v["metadata"]["version"] for v in w.vectors_of("riverside-policy").values()} == {2}


def test_l5_replace_with_identical_file_is_no_change(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    r = w.service.replace("riverside-policy", policy(), "policy.docx", "officer1")
    assert r.outcome == "unchanged" and r.version == 1
    assert w.registry.get("riverside-policy").version == 1


def test_l5_replace_with_another_documents_file_is_refused(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    other = make_docx(para("Other doc", "Heading1") + para("Text."))
    w.service.upload(other, "other.docx", "officer1")
    r = w.service.replace("riverside-policy", other, "other.docx", "officer1")
    assert r.outcome == "duplicate" and r.doc_id == "other-doc"
    assert w.registry.get("riverside-policy").version == 1


def test_l6_replace_keeps_human_labels_and_relabels_the_rest(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    w.service.correct("riverside-policy", "awaab_phase", "all_phases", "officer1")
    w.llm.labels = {**LABELS, "category": "procedure", "awaab_phase": "phase_2"}
    w.service.replace("riverside-policy", policy(extra=" Updated."), "policy.docx", "officer1")
    m = w.registry.get("riverside-policy")
    assert m.labels.awaab_phase == "all_phases" and m.label_source["awaab_phase"] == "human"
    assert m.labels.category == "procedure" and m.label_source["category"] == "llm"


# --- L7, L8: metadata-only changes ---------------------------------------------------------------


def test_l7_correction_rewrites_metadata_without_embedding(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    titan, llm = len(w.titan.requests), w.llm.calls
    r = w.service.correct("riverside-policy", "hazards", ["damp_mould"], "officer2")
    assert r.outcome == "updated"
    assert (r.stats.embedded, r.stats.written, r.stats.deleted) == (0, 3, 0)
    assert (len(w.titan.requests), w.llm.calls) == (titan, llm)
    assert {tuple(v["metadata"]["hazards"]) for v in w.vectors_of("riverside-policy").values()} == {("damp_mould",)}
    m = w.registry.get("riverside-policy")
    assert m.label_source["hazards"] == "human" and m.version == 1


def test_l7_invalid_correction_changes_nothing(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    with pytest.raises(ValueError):
        w.service.correct("riverside-policy", "hazards", ["asbestos"], "officer1")
    assert w.registry.get("riverside-policy").labels.hazards == ["damp_mould", "fire"]


def test_l8_archive_and_restore_without_embedding(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    titan = len(w.titan.requests)
    a = w.service.archive("riverside-policy", "officer1")
    assert a.outcome == "archived" and a.stats.embedded == 0
    assert {v["metadata"]["status"] for v in w.vectors_of("riverside-policy").values()} == {"archived"}
    assert w.registry.get("riverside-policy").status == "archived"
    r = w.service.restore("riverside-policy", "officer1")
    assert r.outcome == "restored" and r.stats.embedded == 0
    assert {v["metadata"]["status"] for v in w.vectors_of("riverside-policy").values()} == {"active"}
    assert len(w.titan.requests) == titan


def test_l8_archived_document_cannot_be_replaced(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    w.service.archive("riverside-policy", "officer1")
    r = w.service.replace("riverside-policy", policy(extra=" x"), "policy.docx", "officer1")
    assert r.outcome == "failed" and "archived" in r.message


# --- L9 to L11: delete and failures ------------------------------------------------------------


def test_l9_delete_leaves_tombstone_and_allows_reupload(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    r = w.service.delete("riverside-policy", "officer2")
    assert r.outcome == "deleted"
    assert w.vectors_of("riverside-policy") == {}
    assert w.registry.get("riverside-policy") is None
    assert w.files.read("riverside-policy", 1, "raw") is None
    stones = w.registry.tombstones()
    assert [(t["doc_id"], t["deleted_by"]) for t in stones] == [("riverside-policy", "officer2")]
    again = w.service.upload(policy(), "policy.docx", "officer1")
    assert again.outcome == "created" and again.doc_id == "riverside-policy"


def test_l10_scanned_pdf_recorded_as_failed(w):
    r = w.service.upload(blank_pdf(), "scan.pdf", "officer1")
    assert r.outcome == "failed" and "no text layer" in r.message
    m = w.registry.get(r.doc_id)
    assert m.state == "failed" and "no text layer" in m.error
    assert w.vectors.store == {} and w.llm.calls == 0


def test_l10_failed_upload_is_not_a_duplicate_target(w):
    w.service.upload(blank_pdf(), "scan.pdf", "officer1")
    assert w.service.upload(blank_pdf(), "scan.pdf", "officer1").outcome == "failed"


def test_l11_failed_replacement_keeps_v1(tmp_path):
    titan = FakeTitan()
    w = World(tmp_path, titan)
    w.service.upload(policy(), "policy.docx", "officer1")
    before = dict(w.vectors.store)
    titan.fail_after = len(titan.requests)  # every further Titan call fails
    r = w.service.replace("riverside-policy", policy(rhp6="Changed."), "policy.docx", "officer1")
    assert r.outcome == "failed" and "Titan unavailable" in r.message
    m = w.registry.get("riverside-policy")
    assert m.version == 1 and m.status == "active" and m.state == "failed"
    assert "v1 is still in use" in m.error
    assert w.vectors.store == before
    assert len(w.registry.history("riverside-policy")) == 1


def test_l11_success_after_failure_clears_the_error(tmp_path):
    titan = FakeTitan()
    w = World(tmp_path, titan)
    w.service.upload(policy(), "policy.docx", "officer1")
    titan.fail_after = len(titan.requests)
    w.service.replace("riverside-policy", policy(rhp6="Changed."), "policy.docx", "officer1")
    titan.fail_after = None
    r = w.service.replace("riverside-policy", policy(rhp6="Changed."), "policy.docx", "officer1")
    assert r.outcome == "replaced"
    m = w.registry.get("riverside-policy")
    assert (m.version, m.state, m.error) == (2, "ready", None)


# --- L12, L13 ---------------------------------------------------------------------------------------


def test_l12_history_lists_every_version(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    w.service.replace("riverside-policy", policy(extra=" a"), "policy-a.docx", "officer2")
    w.service.replace("riverside-policy", policy(extra=" b"), "policy-b.docx", "officer3")
    hist = w.registry.history("riverside-policy")
    assert [(m.version, m.status, m.uploaded_by, m.source) for m in hist] == [
        (1, "superseded", "officer1", "policy.docx"),
        (2, "superseded", "officer2", "policy-a.docx"),
        (3, "active", "officer3", "policy-b.docx"),
    ]
    assert len({m.content_hash for m in hist}) == 3 and all(m.chunk_count == 3 for m in hist)
    assert w.files.read("riverside-policy", 1, "raw") == policy()  # older versions kept


@pytest.mark.parametrize("action", ["archive", "restore", "delete"])
def test_l13_unknown_doc_id(w, action):
    r = getattr(w.service, action)("nope", "officer1")
    assert r.outcome == "failed" and "nope" in r.message


def test_l13_unknown_doc_id_for_replace_and_correct(w):
    assert w.service.replace("nope", policy(), "p.docx", "officer1").outcome == "failed"
    assert w.service.correct("nope", "category", "procedure", "officer1").outcome == "failed"


def test_registry_lists_current_documents(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    w.service.upload(make_docx(para("Other doc", "Heading1") + para("Text.")), "other.docx", "officer1")
    assert [m.doc_id for m in w.registry.all()] == ["other-doc", "riverside-policy"]


def test_l14_relabel_keeps_corrections(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    w.service.correct("riverside-policy", "hazards", ["damp_mould"], "officer1")
    titan = len(w.titan.requests)
    r = w.service.relabel("riverside-policy", "officer1")
    m = w.registry.get("riverside-policy")
    assert r.outcome == "updated" and w.llm.calls == 2
    assert m.labels.hazards == ["damp_mould"] and m.label_source["hazards"] == "human"
    assert r.stats.embedded == 0 and len(w.titan.requests) == titan


# --- AA: faults found in the 15 Dec review (docs/test-plan.md section AA) ---------------------------


def _processing_replacement(w):
    """v1 is live and a v2 replacement has started but not finished."""
    w.service.upload(policy(), "policy.docx", "officer1")
    started = w.service.start_replace("riverside-policy", policy(rhp6="Changed."), "policy.docx", "officer1")
    assert started.outcome == "queued"


@pytest.mark.parametrize("action", ["archive", "restore", "relabel"])
def test_aa1_status_and_label_actions_refused_while_processing(w, action):
    _processing_replacement(w)
    before = w.registry.get("riverside-policy")
    r = getattr(w.service, action)("riverside-policy", "officer1")
    assert r.outcome == "failed" and "still being processed" in r.message
    assert w.registry.get("riverside-policy") == before


def test_aa1_correction_refused_while_processing_and_archive_survives_finish(w):
    _processing_replacement(w)
    r = w.service.correct("riverside-policy", "awaab_phase", "phase_2", "officer1")
    assert r.outcome == "failed" and "still being processed" in r.message
    assert w.service.finish("riverside-policy").outcome == "replaced"
    assert w.registry.get("riverside-policy").status == "active"
    assert w.service.archive("riverside-policy", "officer1").outcome == "archived"


def _failed_replacement_of_v2(tmp_path):
    titan = FakeTitan()
    w = World(tmp_path, titan)
    w.service.upload(policy(), "policy.docx", "officer1")
    w.service.replace("riverside-policy", policy(rhp6="Second."), "policy.docx", "officer1")
    titan.fail_after = len(titan.requests)
    assert w.service.replace("riverside-policy", policy(rhp6="Third."), "policy.docx", "officer1").outcome == "failed"
    titan.fail_after = None
    return w


def test_aa2_current_file_uploaded_after_failed_replacement_is_a_duplicate(tmp_path):
    w = _failed_replacement_of_v2(tmp_path)
    r = w.service.upload(policy(rhp6="Second."), "policy.docx", "officer1")
    assert r.outcome == "duplicate" and r.doc_id == "riverside-policy" and r.version == 2
    assert w.registry.get("riverside-policy").version == 2
    assert [m.version for m in w.registry.history("riverside-policy")] == [1, 2]


def test_aa3_current_file_as_replacement_after_failure_is_no_change(tmp_path):
    w = _failed_replacement_of_v2(tmp_path)
    r = w.service.replace("riverside-policy", policy(rhp6="Second."), "policy.docx", "officer1")
    assert r.outcome == "unchanged" and w.registry.get("riverside-policy").version == 2


def test_aa4_failed_first_upload_can_still_be_retried(tmp_path):
    titan = FakeTitan()
    titan.fail_after = 0
    w = World(tmp_path, titan)
    assert w.service.upload(policy(), "policy.docx", "officer1").outcome == "failed"
    titan.fail_after = None
    r = w.service.upload(policy(), "policy.docx", "officer1")
    assert r.outcome == "created" and r.doc_id == "riverside-policy" and r.version == 1


def test_ab3_upload_with_an_invalid_phase_says_labels_need_review(w):
    w.llm.labels = {**LABELS, "awaab_phase": "phase_9"}
    r = w.service.upload(policy(), "policy.docx", "officer1")
    assert r.outcome == "created"
    assert "Labels need review" in r.message and "awaab_phase" in r.message
    assert "no answer will cite" in r.message


# --- AG: resync from the registry (docs/test-plan.md section AG) ---------------------------------------------


def test_ag1_resync_of_current_vectors_writes_nothing(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    before, llm, titan = w.registry.get("riverside-policy"), w.llm.calls, len(w.titan.requests)
    r = w.service.resync("riverside-policy", "officer1")
    assert r.outcome == "updated" and (r.stats.written, r.stats.embedded, r.stats.unchanged) == (0, 0, 3)
    assert w.registry.get("riverside-policy") == before
    assert (w.llm.calls, len(w.titan.requests)) == (llm, titan)


def test_ag2_resync_restores_a_missing_embedder_key_from_the_cache(w):
    w.service.upload(policy(), "policy.docx", "officer1")
    for v in w.vectors.store.values():
        v["metadata"].pop("embedder")           # how the live vectors look before this change
    titan = len(w.titan.requests)
    first = w.service.resync("riverside-policy", "officer1")
    assert (first.stats.written, first.stats.embedded, first.stats.cache_hits) == (3, 0, 3)
    assert len(w.titan.requests) == titan and all("embedder" in v["metadata"] for v in w.vectors.store.values())
    assert w.service.resync("riverside-policy", "officer1").stats.written == 0


def test_ag3_resync_refuses_unknown_and_busy_documents(w):
    assert w.service.resync("nope", "officer1").outcome == "failed"
    w.service.upload(policy(), "policy.docx", "officer1")
    w.service.start_replace("riverside-policy", policy(rhp6="Changed."), "policy.docx", "officer1")
    writes = w.vectors.writes()
    r = w.service.resync("riverside-policy", "officer1")
    assert r.outcome == "failed" and "still being processed" in r.message and w.vectors.writes() == writes
