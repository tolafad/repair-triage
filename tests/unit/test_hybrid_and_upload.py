"""Sections Y and Z of docs/test-plan.md: hybrid search and the LangSmith upload. No AWS."""
import json
from types import SimpleNamespace

from app import bm25
from app.retrieval import HYBRID, IMPROVED
from tests.unit.test_retrieval import FakeQueryIndex, items, make_search, meta, scores
from tools import eval_upload


class FakeHybridIndex(FakeQueryIndex):
    def list_vectors(self, **kw):
        return {"vectors": [{"key": k, "metadata": md} for k, md in self.items]}


def corpus():
    """30 passages; vector search (position order) never reaches number 25, which has the exact term."""
    found = items(30)
    found[25] = ("doc#25", {**meta(25), "text": "RHP-99 sets the timescale"})
    return found


def run(config, found, top):
    search, q, _, _ = make_search(found, scores([0.9 if i == top else 0.5 for i in range(20)]), config=config)
    search.index.client = FakeHybridIndex(found)
    return search, search.search("what does RHP-99 say")


def test_y1_keyword_ranking():
    assert bm25.rank("rhp-8 leak", ["damp and mould", "RHP-8 water leak", "a leak"], 5) == [1, 2]


def test_y2_fusion_favours_a_key_in_both_lists():
    assert bm25.fuse([["a", "b"], ["c", "b"]], 3)[0] == "b"


def test_y3_hybrid_brings_in_an_exact_term_vector_search_missed():
    search, _ = run(HYBRID, corpus(), top=0)
    assert "doc#25" in [r["key"] for r in search.trace[0]["retrieved"]]
    assert len(search.trace[0]["retrieved"]) == 20 and search.trace[0]["keyword"][0] == "doc#25"


def test_y4_keyword_search_obeys_the_phase_filter():
    found = corpus()
    found[25] = ("doc#25", {**found[25][1], "status": "archived"})
    search, _ = run(HYBRID, found, top=0)
    assert "doc#25" not in [r["key"] for r in search.trace[0]["retrieved"]]


def test_y5_improved_is_unchanged():
    search, _ = run(IMPROVED, corpus(), top=0)
    assert "doc#25" not in [r["key"] for r in search.trace[0]["retrieved"]]
    assert "keyword" not in search.trace[0]


# --- Z: upload ---------------------------------------------------------------------------------


def row(case, question, passed):
    return {"case": case, "question": question, "answer": "a", "kept": [{"heading": "RHP-8"}], "cost_usd": 0.01,
            "ms": 2000, "checks": {"pass": passed, "facts": None, "retrieval_hit": True}}


def test_z1_turns_are_numbered_within_a_case_and_other_files_ignored(tmp_path):
    (tmp_path / "improved.json").write_text(json.dumps(
        {"config": "improved", "rows": [row("F1", "q1", True), row("F1", "q2", False)]}), encoding="utf-8")
    (tmp_path / "run-once.json").write_text("[]", encoding="utf-8")
    runs = eval_upload.load_runs(tmp_path)
    assert list(runs) == ["improved"] and list(runs["improved"]) == ["F1.1", "F1.2"]


def test_z2_checks_that_do_not_apply_are_left_out():
    assert [f["key"] for f in eval_upload.feedback(row("N1", "q", True))] == [
        "pass", "retrieval_hit", "cost_usd", "latency_ms"]


def test_z3_one_dataset_and_one_experiment_per_configuration():
    made, experiments = [], []

    class Client:
        def has_dataset(self, dataset_name):
            return bool(made)

        def create_dataset(self, name, description):
            return SimpleNamespace(id="d1")

        def create_examples(self, dataset_id, examples):
            made.extend(examples)

        def evaluate(self, target, data, evaluators, experiment_prefix, **kw):
            out = target({"turn": "N1.1"})
            experiments.append((experiment_prefix, data, evaluators[0](out)["results"][0]["score"]))

    runs = {"baseline": {"N1.1": row("N1", "q", False)}, "improved": {"N1.1": row("N1", "q", True)}}
    eval_upload.upload(Client(), runs)
    assert len(made) == 1
    assert experiments == [("baseline", eval_upload.DATASET, 0.0), ("improved", eval_upload.DATASET, 1.0)]


# --- AT1, AT2: hybrid-policy = keyword search + the reserved policy place (docs/test-plan.md section AT) ---


def test_at1_hybrid_policy_is_both_flags_and_is_registered():
    from app.retrieval import CONFIGS
    cfg = CONFIGS["hybrid-policy"]
    assert cfg.hybrid and cfg.reserve_policy and cfg.rerank and cfg.use_filter
    assert set(CONFIGS) == {"baseline", "filtered", "improved", "improved-k10", "improved-policy", "hybrid",
                            "hybrid-policy"}


def test_at2_a_policy_passage_found_only_by_keyword_takes_the_fourth_place():
    from app.retrieval import CONFIGS
    found = corpus()
    found[25] = ("doc#25", {**found[25][1], "category": "landlord_policy"})
    found = [(k, md if k == "doc#25" else {**md, "category": "legislation_guidance"}) for k, md in found]

    def search_with(config, score_list):
        search, *_ = make_search(found, scores(score_list), config=config)
        search.index.client = FakeHybridIndex(found)
        return search, [p.uri for p in search.search("what does RHP-99 say")]

    probe, _ = search_with(CONFIGS["hybrid"], [0.5] * 20)
    pos = [r["key"] for r in probe.trace[0]["retrieved"]].index("doc#25")
    score_list = [0.5 if i == pos else round(0.95 - 0.01 * i, 2) for i in range(20)]
    _, plain = search_with(CONFIGS["hybrid"], score_list)
    kept_search, kept = search_with(CONFIGS["hybrid-policy"], score_list)
    assert "doc#25" not in plain
    assert len(kept) == 4 and kept[-1] == "doc#25" and kept_search.trace[0]["reserved"] == "doc#25"
