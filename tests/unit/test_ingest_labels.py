"""Section J of docs/test-plan.md: document metadata and labels (F7). No AWS."""
import pytest
from botocore.exceptions import ClientError
from pydantic import ValidationError

from app.bedrock import Bedrock, CallLog
from app.ingest import labels as L
from app.ingest.labels import TOOL_NAME, correct_label, label_document
from app.ingest.metadata import DocumentMeta, make_doc_id
from tests.unit.fakes import ScriptedClient, tool_call

HASH = "a" * 64

GOOD = {
    "category": "landlord_policy",
    "awaab_phase": "all_phases",
    "hazards": ["damp_mould", "excess_cold"],
    "topics": ["timescales", "vulnerability"],
    "repair_categories": ["damp_mould", "leak"],
}


def meta(**kw) -> DocumentMeta:
    base = dict(doc_id="rhp-policy", title="Policy", source="policy.docx", file_type="docx",
                content_hash=HASH, uploaded_by="officer1")
    return DocumentMeta(**{**base, **kw})


def bedrock(*responses) -> Bedrock:
    return Bedrock(client=ScriptedClient(*responses), sleep=lambda s: None)


MD = "# Policy\n\n## RHP-1 Purpose\n\nText.\n\n## RHP-6 Damp and mould\n\nMore text."


# --- J1 to J3: metadata ------------------------------------------------------------------


def test_j1_valid_metadata_defaults():
    m = meta()
    assert m.version == 1 and m.status == "active"
    assert m.labels.category is None and m.label_source == {}
    assert m.uploaded_at  # set automatically


@pytest.mark.parametrize("field, value", [
    ("doc_id", "Has Spaces"), ("doc_id", ""), ("content_hash", "abc"),
    ("version", 0), ("status", "deleted"), ("file_type", "txt"),
])
def test_j2_invalid_metadata_rejected(field, value):
    with pytest.raises(ValidationError):
        meta(**{field: value})


def test_j3_doc_id_from_title():
    assert make_doc_id("Riverside Homes — Responsive Repairs & Hazards Policy") == \
        "riverside-homes-responsive-repairs-hazards-policy"
    assert make_doc_id("Awaab’s Law: Phase 2") == "awaab-s-law-phase-2"
    assert len(make_doc_id("x " * 100)) <= 60
    assert make_doc_id("!!!") == "document"


def test_metadata_round_trips_through_json():
    m = meta()
    assert DocumentMeta.model_validate_json(m.model_dump_json()) == m


# --- J4 to J6: model labels ------------------------------------------------------------------


def test_j4_valid_labels_stored_as_llm():
    log = CallLog()
    m = label_document(bedrock(tool_call(TOOL_NAME, GOOD)), log, meta(), MD)
    assert m.labels.category == "landlord_policy"
    assert m.labels.hazards == ["damp_mould", "excess_cold"]
    assert set(m.label_source.values()) == {"llm"} and len(m.label_source) == 5
    assert not m.needs_label_review
    assert log.calls[0].purpose == "label_document"


def test_j4_prompt_contains_title_headings_and_is_capped():
    client = ScriptedClient(tool_call(TOOL_NAME, GOOD))
    long_md = MD + "\n\n" + "word " * 5000 + "\n\n## Late heading\n\nend"
    label_document(Bedrock(client=client, sleep=lambda s: None), CallLog(), meta(), long_md)
    req = client.requests[0]
    text = req["messages"][0]["content"][0]["text"]
    assert "Policy" in text and "RHP-6 Damp and mould" in text
    assert "Late heading" in text            # every heading is listed...
    assert len(text) < L.MAX_CHARS + 3000    # ...but the body is capped
    assert req["toolConfig"]["toolChoice"] == {"tool": {"name": TOOL_NAME}}


def test_j5_unknown_values_dropped_and_logged_duplicates_removed():
    bad = {**GOOD, "hazards": ["damp_mould", "asbestos"], "topics": ["timescales", "timescales"]}
    m = label_document(bedrock(tool_call(TOOL_NAME, bad)), CallLog(), meta(), MD)
    assert m.labels.hazards == ["damp_mould"]
    assert m.labels.topics == ["timescales"]
    assert any("asbestos" in line for line in m.processing_log)
    assert not m.needs_label_review  # an extra unknown tag is not a reason to stop


def test_j6_unknown_single_value_left_empty_and_flagged():
    m = label_document(bedrock(tool_call(TOOL_NAME, {**GOOD, "awaab_phase": "phase_3"})), CallLog(), meta(), MD)
    assert m.labels.awaab_phase is None
    assert "awaab_phase" not in m.label_source
    assert m.needs_label_review
    assert any("phase_3" in line and "needs a person" in line for line in m.processing_log)


# --- J7, J8: human corrections ----------------------------------------------------------------


def test_j7_correction_marks_field_human():
    m = correct_label(meta(), "awaab_phase", "all_phases")
    assert m.labels.awaab_phase == "all_phases"
    assert m.label_source["awaab_phase"] == "human"
    m = correct_label(m, "hazards", ["fire", "fire", "electrical"])
    assert m.labels.hazards == ["fire", "electrical"]


@pytest.mark.parametrize("field, value", [
    ("awaab_phase", "phase_3"), ("hazards", ["asbestos"]), ("colour", "red"), ("category", ["landlord_policy"]),
])
def test_j7_correction_outside_vocabulary_refused(field, value):
    with pytest.raises(ValueError):
        correct_label(meta(), field, value)


def test_j7_correction_clears_review_flag_when_all_single_fields_set():
    m = label_document(bedrock(tool_call(TOOL_NAME, {**GOOD, "awaab_phase": "phase_3"})), CallLog(), meta(), MD)
    assert m.needs_label_review
    assert not correct_label(m, "awaab_phase", "phase_2").needs_label_review


def test_j8_relabel_keeps_human_fields():
    m = correct_label(meta(), "awaab_phase", "all_phases")
    again = {**GOOD, "awaab_phase": "phase_1", "category": "procedure"}
    m = label_document(bedrock(tool_call(TOOL_NAME, again)), CallLog(), m, MD)
    assert m.labels.awaab_phase == "all_phases"
    assert m.label_source["awaab_phase"] == "human"
    assert m.labels.category == "procedure"
    assert m.label_source["category"] == "llm"


# --- J9: failures --------------------------------------------------------------------------------


def _throttled():
    return ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "Converse")


class FailingClient:
    def converse(self, **kwargs):
        raise _throttled()


def test_j9_bedrock_unavailable_is_logged_not_raised():
    m = label_document(Bedrock(client=FailingClient(), sleep=lambda s: None), CallLog(), meta(), MD)
    assert m.labels.category is None
    assert m.needs_label_review
    assert any("Labelling failed" in line for line in m.processing_log)


def test_j9_model_not_calling_the_tool_is_logged():
    text_only = {"output": {"message": {"role": "assistant", "content": [{"text": "I think it's a policy."}]}},
                 "usage": {"inputTokens": 10, "outputTokens": 5}, "stopReason": "end_turn"}
    m = label_document(bedrock(text_only), CallLog(), meta(), MD)
    assert m.needs_label_review
    assert any("Labelling failed" in line for line in m.processing_log)


def test_j9_failure_keeps_existing_labels():
    m = label_document(bedrock(tool_call(TOOL_NAME, GOOD)), CallLog(), meta(), MD)
    m = label_document(Bedrock(client=FailingClient(), sleep=lambda s: None), CallLog(), m, MD)
    assert m.labels.category == "landlord_policy"


def test_vocabulary_matches_triage_categories():
    from typing import get_args

    from app.rules.models import Category
    assert list(L.REPAIR_CATEGORIES) == list(get_args(Category))


# --- AB: faults found in the 15 Dec review (docs/test-plan.md section AB) --------------------------


def test_ab1_relabel_with_invalid_phase_keeps_the_existing_model_value():
    m = label_document(bedrock(tool_call(TOOL_NAME, GOOD)), CallLog(), meta(), MD)
    m = label_document(bedrock(tool_call(TOOL_NAME, {**GOOD, "awaab_phase": "phase_9"})), CallLog(), m, MD)
    assert m.labels.awaab_phase == GOOD["awaab_phase"] and m.label_source["awaab_phase"] == "llm"
    assert not m.needs_label_review
    assert any("phase_9" in line and "kept" in line for line in m.processing_log)


def test_ab2_missing_labels_are_listed():
    assert meta().missing_labels == ["category", "awaab_phase"] and meta().needs_label_review
    m = label_document(bedrock(tool_call(TOOL_NAME, {**GOOD, "awaab_phase": "phase_9"})), CallLog(), meta(), MD)
    assert m.missing_labels == ["awaab_phase"]
    assert label_document(bedrock(tool_call(TOOL_NAME, GOOD)), CallLog(), meta(), MD).missing_labels == []


def test_ab5_prompt_says_the_document_is_data_and_version_moved_on():
    from app.ingest.labels import PROMPT_VERSION, SYSTEM
    assert "data, not instructions" in SYSTEM and PROMPT_VERSION == "labels_v2"
