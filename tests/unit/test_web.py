"""The web app with a fake pipeline and a temporary store. Spec: test plan R1-R3, E7-E11 on the form."""
import re
from io import BytesIO

import pytest

from app.pipeline import CaseResult
from app.store import AlreadyDecided, LocalStore
from app.web import create_app

PROPERTIES = {"RH-10482": {"property_ref": "RH-10482", "home": "2-bed flat, 3rd floor",
                           "household": [{"role": "tenant", "age": 34}, {"role": "child", "age": 3}]}}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
DECISION = {"priority": 2, "issues": [{"issue": {"category": "damp_mould", "description": "Black mould in bedroom",
                                                 "hazards": [], "room": None, "contained": None},
                                       "priority": 2, "rule_refs": ["RHP-4", "RHP-6"]}],
            "review_reasons": ["Photo does not show the problem described: contact the tenant (RHP-11)"],
            "rule_refs": ["RHP-4", "RHP-6"], "awaabs_law_applies": True, "referral": None,
            "temporary_heating": False}
DEADLINES = {"investigate_by": "2026-11-23", "written_summary_rule": "within 3 working days of the investigation concluding",
             "safety_work_rule": "within 5 working days of the investigation concluding",
             "make_safe_by": None, "complete_by": None, "temporary_heating_by": None}


def triaged_result(**over):
    r = CaseResult(status="needs_review", decision=DECISION, deadlines=DEADLINES,
                   summary="Recurring mould is a significant hazard [S1].",
                   citations=[{"id": "S1", "supports": "recurring mould", "source": "Riverside Homes repairs policy, RHP-6",
                               "page": None}],
                   passages=[{"id": "S1", "source": "Riverside Homes repairs policy, RHP-6", "uri": "s3://x",
                              "page": None, "score": 0.6, "text": "Mould that returns after treatment is P2."}],
                   review_reasons=list(DECISION["review_reasons"]),
                   photos=[{"name": "m.png", "matches_description": False, "shows_less_than_described": False,
                            "image_quality": "clear", "hazards_seen": [], "summary": "A cat on a sofa."}],
                   calls=[{"purpose": "extraction", "attempts": 1, "latency_ms": 900, "cost_usd": 0.003}],
                   total_cost_usd=0.003)
    for k, v in over.items():
        setattr(r, k, v)
    return r


class FakeRunner:
    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, text, ref, photos, reported_at):
        self.calls.append((text, ref, photos, reported_at))
        return self.result


@pytest.fixture
def make(tmp_path):
    def _make(result=None):
        runner = FakeRunner(result or triaged_result())
        app = create_app(LocalStore(tmp_path), runner, PROPERTIES, password="pw", secret_key="test")
        app.config["TESTING"] = True
        return app, runner
    return _make


def csrf(client):
    with client.session_transaction() as s:
        s.setdefault("csrf", "tok")
        return s["csrf"]


def login(client, name="Tola"):
    return client.post("/login", data={"name": name, "password": "pw", "csrf": csrf(client)})


def submit(client, text="Black mould is back in my son's bedroom.", ref="RH-10482", photos=()):
    data = {"text": text, "property_ref": ref, "csrf": csrf(client)}
    if photos:
        data["photos"] = list(photos)
    return client.post("/cases", data=data, content_type="multipart/form-data")


def new_case(client):
    r = submit(client)
    assert r.status_code == 302
    return r.headers["Location"].rsplit("/", 1)[-1]


# ---------- access ----------
def test_pages_need_sign_in(make):
    app, _ = make()
    c = app.test_client()
    assert c.get("/").status_code == 302 and "/login" in c.get("/queue").headers["Location"]


def test_wrong_password_is_refused(make):
    app, _ = make()
    c = app.test_client()
    r = c.post("/login", data={"name": "Tola", "password": "nope", "csrf": csrf(c)})
    assert b"not right" in r.data and c.get("/").status_code == 302


def test_post_without_csrf_token_is_refused(make):
    app, runner = make()
    c = app.test_client()
    login(c)
    assert c.post("/cases", data={"text": "x" * 20, "property_ref": "RH-10482"}).status_code == 400
    assert runner.calls == []


def test_app_will_not_start_without_a_password(tmp_path):
    with pytest.raises(RuntimeError):
        create_app(LocalStore(tmp_path), FakeRunner(None), PROPERTIES, password="")


# ---------- submitting ----------
def test_submit_runs_the_pipeline_and_shows_the_case(make):
    app, runner = make()
    c = app.test_client()
    login(c)
    r = submit(c, photos=[(BytesIO(PNG), "m.png")])
    assert r.status_code == 302
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert runner.calls[0][1] == "RH-10482" and runner.calls[0][2] == [("m.png", PNG)]
    assert "P2 Significant hazard" in page
    assert "Investigate within 10 working days, by Monday 23 November 2026" in page   # rules' wording
    assert "contact the tenant" in page and "[S1]" in page
    assert "Mould that returns after treatment is P2." in page                       # the source passage
    assert "Approve as P2" in page
    photo_url = re.search(r'src="(/cases/[^"]+/photos/0)"', page).group(1)
    img = c.get(photo_url)
    assert img.status_code == 200 and img.mimetype == "image/png" and img.data == PNG


def test_rejected_report_returns_to_the_form_and_is_not_stored(make):      # E7-E9
    app, _ = make(CaseResult(status="rejected", message="We can't find that property reference."))
    c = app.test_client()
    login(c)
    r = submit(c, text="Leak under the sink here.", ref="RH-99999")
    assert r.status_code == 400 and b"find that property reference" in r.data
    assert b"Leak under the sink here." in r.data                              # what they typed is kept
    assert b"No cases" in c.get("/queue?all=1").data


def test_not_a_repair_is_explained_not_stored(make):                          # E11
    app, _ = make(CaseResult(status="not_a_repair", message="This doesn't look like a repair report: opening hours"))
    c = app.test_client()
    login(c)
    r = submit(c, text="What time does your office open?")
    assert r.status_code == 400 and b"look like a repair report" in r.data


def test_report_text_is_escaped(make):
    app, _ = make()
    c = app.test_client()
    login(c)
    r = submit(c, text="<script>alert(1)</script> mould in the bedroom")
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page


# ---------- queue ----------
def test_queue_lists_open_cases_most_urgent_first(make, tmp_path):
    app, runner = make()
    c = app.test_client()
    login(c)
    new_case(c)                                                  # P2
    p1 = {**DECISION, "priority": 1}
    runner.result = triaged_result(decision=p1, deadlines={**DEADLINES, "investigate_by": None,
                                                           "make_safe_by": "2026-11-10T10:00:00+00:00"})
    new_case(c)                                                  # P1, added second
    page = c.get("/queue").get_data(as_text=True)
    assert page.index(">P1<") < page.index(">P2<")
    assert "Make safe by 10:00 Tue 10 Nov" in page


# ---------- reviewer decisions (R1-R3) ----------
def test_r1_approve_records_reviewer_and_time(make):
    app, _ = make()
    c = app.test_client()
    login(c, "Officer Ade")
    case_id = new_case(c)
    r = c.post(f"/cases/{case_id}/decision", data={"action": "approve", "csrf": csrf(c)})
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Approved" in page and "Officer Ade" in page and "UTC" in page
    assert "Your decision" not in page                                          # no second form
    assert "No cases waiting" in c.get("/queue").get_data(as_text=True)          # left the queue


def test_r2_override_needs_a_reason_and_keeps_the_ai_assessment(make):
    app, _ = make()
    c = app.test_client()
    login(c)
    case_id = new_case(c)
    r = c.post(f"/cases/{case_id}/decision", data={"action": "override", "priority": "4", "csrf": csrf(c)})
    assert b"give a reason" in c.get(r.headers["Location"]).data
    c.post(f"/cases/{case_id}/decision",
           data={"action": "override", "priority": "4", "reason": "Tenant confirmed: one small patch", "csrf": csrf(c)})
    page = c.get(f"/cases/{case_id}").get_data(as_text=True)
    assert "Overridden" in page and "P4 Routine" in page and "one small patch" in page
    assert "P2 Significant hazard" in page                                      # rules' original still shown


def test_r3_second_decision_is_refused(make):
    app, _ = make()
    c1, c2 = app.test_client(), app.test_client()
    login(c1, "First")
    login(c2, "Second")
    case_id = new_case(c1)
    assert c1.post(f"/cases/{case_id}/decision", data={"action": "approve", "csrf": csrf(c1)}).status_code == 302
    r = c2.post(f"/cases/{case_id}/decision",
                data={"action": "override", "priority": "1", "reason": "x", "csrf": csrf(c2)})
    assert r.status_code == 409 and b"already decided" in r.data
    page = c2.get(f"/cases/{case_id}").get_data(as_text=True)
    assert "First" in page and "Overridden" not in page


def test_store_decision_is_conditional(tmp_path):
    store = LocalStore(tmp_path)
    from datetime import datetime, timezone
    store.save_case("C-1", "text", "RH-10482", datetime.now(timezone.utc), [], triaged_result())
    store.decide("C-1", "approve", "A")
    with pytest.raises(AlreadyDecided):
        store.decide("C-1", "approve", "B")
    assert store.get("C-1")["decision"]["reviewer"] == "A"


def test_manual_triage_case_can_only_be_overridden(make):
    app, _ = make(CaseResult(status="manual_triage", message="The AI service was unavailable."))
    c = app.test_client()
    login(c)
    case_id = new_case(c)
    page = c.get(f"/cases/{case_id}").get_data(as_text=True)
    assert "Approve as" not in page and "The AI service was unavailable" in page
    r = c.post(f"/cases/{case_id}/decision", data={"action": "approve", "csrf": csrf(c)})
    assert b"no AI assessment to approve" in c.get(r.headers["Location"]).data


def test_photo_path_cannot_leave_the_store(tmp_path):
    store = LocalStore(tmp_path)
    (tmp_path / "secret.txt").write_text("x")
    with pytest.raises(KeyError):
        store.photo("../secret.txt")


def test_case_and_decision_are_logged_at_info(make, caplog):     # CloudWatch, 11 Nov
    import logging
    app, _ = make()
    c = app.test_client()
    login(c)
    with caplog.at_level(logging.INFO, logger=app.logger.name):
        case_id = new_case(c)
        c.post(f"/cases/{case_id}/decision", data={"action": "approve", "csrf": csrf(c)})
    events = [r.getMessage() for r in caplog.records]
    assert any('"event": "case_created"' in e and '"priority": 2' in e for e in events)
    assert any('"event": "case_decided"' in e for e in events)
    assert app.logger.getEffectiveLevel() == logging.INFO
