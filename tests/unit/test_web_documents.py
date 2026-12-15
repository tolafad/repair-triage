"""Section N of docs/test-plan.md: the Documents page. No AWS."""
import io
import json
import logging

import pytest

from app.store import LocalStore
from app.users import UserStore
from app.web import create_app
from tests.unit.test_ingest_extract import blank_pdf, make_docx, para
from tests.unit.test_ingest_service import World, policy
from tests.unit.test_web import PROPERTIES, FakeRunner, csrf, triaged_result

PASSWORD = "test password 123"


class InlineWorker:
    """Runs each job at once (the real app uses one background thread)."""
    def submit(self, fn, *args):
        fn(*args)


class HeldWorker:
    """Keeps jobs until run_all(), so a test can see the 'processing' state."""
    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        self.jobs.append((fn, args))

    def run_all(self):
        while self.jobs:
            fn, args = self.jobs.pop(0)
            fn(*args)


@pytest.fixture
def make(tmp_path):
    def _make(worker=None):
        world = World(tmp_path)
        users = UserStore(tmp_path / "users.sqlite")
        users.add("ed", "Ed Editor", "editor", PASSWORD)
        users.add("olly", "Olly Officer", "officer", PASSWORD)
        app = create_app(LocalStore(tmp_path / "cases"), FakeRunner(triaged_result()), PROPERTIES, users,
                         secret_key="test", documents=world.service, worker=worker or InlineWorker())
        app.config["TESTING"] = True
        return app, world
    return _make


def signed_in(app, username):
    c = app.test_client()
    c.post("/login", data={"username": username, "password": PASSWORD, "csrf": csrf(c)})
    return c


def upload(c, data, name="policy.docx", url="/documents"):
    return c.post(url, data={"file": (io.BytesIO(data), name), "csrf": csrf(c)},
                  content_type="multipart/form-data")


# --- N1, N2: who can do what ---------------------------------------------------------------


def test_n1_officer_sees_list_without_editor_controls(make):
    app, world = make()
    world.service.upload(policy(), "policy.docx", "ed")
    page = signed_in(app, "olly").get("/documents").get_data(as_text=True)
    assert "Riverside Policy" in page and "riverside-policy" in page
    assert "landlord_policy" in page and "v1" in page
    assert 'name="file"' not in page
    doc = signed_in(app, "olly").get("/documents/riverside-policy").get_data(as_text=True)
    assert "Archive" not in doc and "Replace" not in doc and "Delete" not in doc


@pytest.mark.parametrize("path, data", [
    ("/documents", None),
    ("/documents/riverside-policy/replace", None),
    ("/documents/riverside-policy/labels", {"category": "procedure"}),
    ("/documents/riverside-policy/archive", {}),
    ("/documents/riverside-policy/restore", {}),
    ("/documents/riverside-policy/delete", {"confirm": "riverside-policy"}),
])
def test_n2_officer_gets_403_and_nothing_changes(make, path, data):
    app, world = make()
    world.service.upload(policy(), "policy.docx", "ed")
    before = world.registry.get("riverside-policy")
    c = signed_in(app, "olly")
    if data is None:
        r = upload(c, policy(extra=" x"), url=path)
    else:
        r = c.post(path, data={**data, "csrf": csrf(c)})
    assert r.status_code == 403
    assert world.registry.get("riverside-policy") == before
    assert len(world.registry.all()) == 1


def test_n2_signed_out_is_sent_to_login(make):
    app, _ = make()
    r = app.test_client().get("/documents")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


# --- N3 to N7: uploads -------------------------------------------------------------------------


def test_n3_upload_shows_processing_then_ready(make):
    worker = HeldWorker()
    app, world = make(worker)
    c = signed_in(app, "ed")
    r = upload(c, policy())
    assert r.status_code == 302 and r.headers["Location"].endswith("/documents/riverside-policy")
    page = c.get("/documents/riverside-policy").get_data(as_text=True)
    assert "processing" in page and 'http-equiv="refresh"' in page
    assert world.vectors.store == {}
    worker.run_all()
    page = c.get("/documents/riverside-policy").get_data(as_text=True)
    assert "ready" in page and 'http-equiv="refresh"' not in page
    assert "landlord_policy" in page and len(world.vectors.store) == 3


def test_n4_duplicate_upload_queues_nothing(make):
    worker = HeldWorker()
    app, world = make(worker)
    c = signed_in(app, "ed")
    upload(c, policy())
    worker.run_all()
    r = upload(c, policy(), name="copy.docx")
    assert worker.jobs == []
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Duplicate of riverside-policy v1" in page


@pytest.mark.parametrize("data, name, message", [
    (None, None, "Choose a PDF or Word"),
    (b"hello", "notes.txt", "Only PDF and Word"),
    (b"MZ\x90\x00", "tool.exe", "Only PDF and Word"),
    (b"", "empty.docx", "empty"),
    (b"%PDF-" + b"x" * (10 * 1024 * 1024), "big.pdf", "10 MB"),
])
def test_n5_upload_checks_before_any_work(make, data, name, message):
    worker = HeldWorker()
    app, world = make(worker)
    c = signed_in(app, "ed")
    if data is None:
        r = c.post("/documents", data={"csrf": csrf(c)})
    else:
        r = upload(c, data, name=name)
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert message in page
    assert worker.jobs == [] and world.registry.all() == []


def test_n5_content_decides_type_not_extension(make):
    app, world = make()
    c = signed_in(app, "ed")
    r = upload(c, b"not really a word file", name="fake.docx")
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Unsupported file type" in page
    assert world.vectors.store == {}


def test_n6_scanned_pdf_shows_failed(make):
    app, _ = make()
    c = signed_in(app, "ed")
    r = upload(c, blank_pdf(), name="scan.pdf")
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "failed" in page and "no text layer" in page


def test_n7_replace_adds_a_version(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    r = upload(c, policy(rhp6="Black mould over 1m2 is P1."), url="/documents/riverside-policy/replace")
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert world.registry.get("riverside-policy").version == 2
    assert "superseded" in page and "v2" in page


# --- N8 to N10: labels, archive, delete --------------------------------------------------------


def test_n8_label_correction_saved_as_human(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    r = c.post("/documents/riverside-policy/labels", data={
        "category": "landlord_policy", "awaab_phase": "all_phases", "hazards": ["damp_mould"],
        "topics": ["timescales"], "repair_categories": ["damp_mould"], "csrf": csrf(c)})
    assert r.status_code == 302
    m = world.registry.get("riverside-policy")
    assert m.labels.awaab_phase == "all_phases" and m.label_source["awaab_phase"] == "human"
    assert m.labels.hazards == ["damp_mould"] and m.label_source["hazards"] == "human"
    assert m.label_source["category"] == "llm"  # unchanged fields stay as they were
    page = c.get("/documents/riverside-policy").get_data(as_text=True)
    assert "corrected by a person" in page


def test_n8_value_outside_vocabulary_gives_400(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    r = c.post("/documents/riverside-policy/labels", data={
        "category": "landlord_policy", "awaab_phase": "phase_9", "csrf": csrf(c)})
    assert r.status_code == 400
    assert world.registry.get("riverside-policy").labels.awaab_phase == "phase_1"


def test_n9_archive_and_restore(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    c.post("/documents/riverside-policy/archive", data={"csrf": csrf(c)})
    listing = c.get("/documents").get_data(as_text=True)
    assert world.registry.get("riverside-policy").status == "archived"
    link = 'href="/documents/riverside-policy"'  # the row link (the flash message also names the document)
    assert listing.index("Archived documents") < listing.index(link)
    c.post("/documents/riverside-policy/restore", data={"csrf": csrf(c)})
    assert world.registry.get("riverside-policy").status == "active"


def test_n10_delete_needs_the_id_typed(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    r = c.post("/documents/riverside-policy/delete", data={"confirm": "wrong", "csrf": csrf(c)})
    assert world.registry.get("riverside-policy") is not None
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Not deleted" in page and "You typed &#39;wrong&#39;" in page
    r = c.post("/documents/riverside-policy/delete", data={"confirm": "", "csrf": csrf(c)})
    assert "The box was empty" in c.get(r.headers["Location"]).get_data(as_text=True)
    c.post("/documents/riverside-policy/delete", data={"confirm": "riverside-policy", "csrf": csrf(c)})
    assert world.registry.get("riverside-policy") is None
    assert 'href="/documents/riverside-policy"' not in c.get("/documents").get_data(as_text=True)


def test_unknown_document_is_404(make):
    app, _ = make()
    assert signed_in(app, "olly").get("/documents/nope").status_code == 404


# --- N11 to N13: escaping, logging, CSRF ----------------------------------------------------------


def test_n11_script_in_title_is_shown_as_text(make):
    app, _ = make()
    c = signed_in(app, "ed")
    evil = make_docx(para("&lt;script&gt;alert(1)&lt;/script&gt; Policy", "Heading1") + para("Text."))
    r = upload(c, evil, name="<b>x</b>.docx")
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_n12_each_action_logs_one_line_without_text(make, caplog):
    app, _ = make()
    c = signed_in(app, "ed")
    with caplog.at_level(logging.INFO):
        upload(c, policy())
        c.post("/documents/riverside-policy/archive", data={"csrf": csrf(c)})
    events = [json.loads(r.getMessage()) for r in caplog.records if r.getMessage().startswith("{")]
    docs = [e for e in events if e["event"].startswith("document_")]
    assert [e["event"] for e in docs] == ["document_uploaded", "document_archived"]
    assert all(e["user"] == "ed" and e["doc_id"] == "riverside-policy" for e in docs)
    assert not any("mould" in json.dumps(e) for e in docs)


def test_n13_forms_need_csrf(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    assert c.post("/documents/riverside-policy/archive").status_code == 400
    assert world.registry.get("riverside-policy").status == "active"


def test_n10_confirmation_ignores_case_and_spaces(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    c.post("/documents/riverside-policy/delete", data={"confirm": "  Riverside-Policy ", "csrf": csrf(c)})
    assert world.registry.get("riverside-policy") is None


def test_n10_confirmation_box_is_required(make):
    app, world = make()
    c = signed_in(app, "ed")
    upload(c, policy())
    page = c.get("/documents/riverside-policy").get_data(as_text=True)
    assert 'name="confirm" autocomplete="off" required' in page


# --- W1 to W3: the category filter --------------------------------------------------------


@pytest.mark.parametrize("query, shown", [
    ("", True),
    ("?category=landlord_policy", True),
    ("?category=procedure", False),
    ("?category=nonsense", True),
])
def test_w_category_filter(make, query, shown):
    app, world = make()
    world.service.upload(policy(), "policy.docx", "ed")
    page = signed_in(app, "olly").get("/documents" + query).get_data(as_text=True)
    assert ("/documents/riverside-policy" in page) is shown


# --- AA5, AA6: refusals while a document is processing (docs/test-plan.md section AA) ---------------


def test_aa5_archive_while_processing_says_so_and_changes_nothing(make):
    worker = HeldWorker()
    app, world = make(worker)
    c = signed_in(app, "ed")
    upload(c, policy())  # held: the document is still "processing"
    r = c.post("/documents/riverside-policy/archive", data={"csrf": csrf(c)})
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "still being processed" in page
    worker.run_all()
    assert world.registry.get("riverside-policy").status == "active"


def test_aa6_label_correction_while_processing_is_not_reported_as_done(make):
    worker = HeldWorker()
    app, world = make(worker)
    c = signed_in(app, "ed")
    upload(c, policy())
    r = c.post("/documents/riverside-policy/labels", data={
        "category": "landlord_policy", "awaab_phase": "all_phases", "csrf": csrf(c)})
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "still being processed" in page and "Corrected" not in page
    worker.run_all()
    m = world.registry.get("riverside-policy")
    assert m.labels.awaab_phase == "phase_1" and m.label_source.get("awaab_phase") == "llm"


def test_ab4_label_review_warning_on_list_and_page(make):
    app, world = make()
    world.llm.labels = {**world.llm.labels, "awaab_phase": "phase_9"}
    c = signed_in(app, "ed")
    upload(c, policy())
    assert "Needs label review" in c.get("/documents").get_data(as_text=True)
    assert "Needs label review" in c.get("/documents/riverside-policy").get_data(as_text=True)


def test_ab4_no_warning_when_labels_are_complete_or_processing(make):
    worker = HeldWorker()
    app, world = make(worker)
    c = signed_in(app, "ed")
    upload(c, policy())
    assert "Needs label review" not in c.get("/documents").get_data(as_text=True)  # still processing
    worker.run_all()
    assert "Needs label review" not in c.get("/documents").get_data(as_text=True)
    assert "Needs label review" not in c.get("/documents/riverside-policy").get_data(as_text=True)
