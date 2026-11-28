"""The web app: a staff tool for repairs officers. Not a chat screen.

  /login            sign in with a username and password (F5; roles officer and editor)
  /                 new report: property reference, the tenant's words, up to 3 photos
  POST /cases       runs the triage pipeline, stores the case, shows the case page
  /cases/<id>       the case: priority and deadlines (from the rules), review reasons,
                    the checked summary with its sources, questions for the tenant,
                    photo findings, what the checks removed, cost and model calls
  /queue            open cases, most urgent first
  POST /cases/<id>/decision   approve, or override with a priority and a reason

Everything the officer acts on (priority, deadlines, review reasons) is rendered from the
rules' output, never from the model's prose (pattern P2). Jinja escapes all text, so a
report containing HTML or script is shown as text.

Run locally:
    $env:AWS_PROFILE = "personal"
    uv run python tools/users.py add <username> --role editor   # once; asks for the password
    uv run flask --app "app.web:create_default_app()" run
"""
import hmac
import json
import logging
import os
import secrets
import uuid
from datetime import date, datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Callable

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.exceptions import RequestEntityTooLarge

from app import config
from app.checks import PRIORITY_NAMES, decision_wording
from app.rules.phases import to_uk
from app.store import OPEN, AlreadyDecided, CaseNotFound, new_case_id
from app.tracing import request_id
from app.users import SignInFailed, UserStore
from app.web_documents import register_document_routes
from app.validation import MAX_PHOTOS, detect_image_format

# Accept up to 25 MB per request so an oversized photo reaches the validator and gets its
# own message ("Photos must be under 5 MB"), rather than a generic 413 (test E8 is 12 MB).
MAX_REQUEST_BYTES = 25 * 1024 * 1024
STATUS_LABELS = {"needs_review": "Needs review", "triaged": "Triaged", "manual_triage": "Manual triage",
                 "approved": "Approved", "overridden": "Overridden"}

def short_deadline(dl: dict | None) -> str:
    """One line for the queue, e.g. 'Make safe by 10:00 Tue 10 Nov'."""
    dl = dl or {}
    if dl.get("make_safe_by"):
        t = to_uk(datetime.fromisoformat(dl["make_safe_by"]))
        return f"Make safe by {t.strftime('%H:%M %a')} {t.day} {t.strftime('%b')}"
    for key, verb in (("investigate_by", "Investigate"), ("complete_by", "Complete")):
        if dl.get(key):
            d = date.fromisoformat(dl[key])
            return f"{verb} by {d.strftime('%a')} {d.day} {d.strftime('%b')}"
    return "—"


class RequestIdFilter(logging.Filter):
    """Adds the request ID to the app's JSON log lines."""
    def filter(self, record):
        rid = request_id.get()
        if rid and isinstance(record.msg, str) and record.msg.startswith("{") and not record.args:
            try:
                record.msg = json.dumps({**json.loads(record.msg), "request_id": rid})
            except ValueError:
                pass
        return True


Runner = Callable[[str, str, list[tuple[str, bytes]], datetime], object]


def create_app(store, runner: Runner, properties: dict[str, dict], users: UserStore,
               secret_key: str | None = None, documents=None, worker=None, assistant=None) -> Flask:
    """documents: a DocumentService (the Documents page is only added when given);
    assistant: an Assistant (the assistant and settings pages are only added when given);
    worker: anything with submit(fn, *args), running document processing off the request."""
    if users is None:
        raise RuntimeError("A user store is required (per-user sign-in, F5).")
    app = Flask(__name__)
    # Flask's logger inherits WARNING, so the case_created / case_decided INFO lines were
    # dropped on AWS (only gunicorn's access log reached CloudWatch, 11 Nov). Log at INFO.
    app.logger.setLevel(logging.INFO)
    app.logger.addFilter(RequestIdFilter())
    app.config.update(SECRET_KEY=secret_key or secrets.token_hex(32), MAX_CONTENT_LENGTH=MAX_REQUEST_BYTES,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

    # ---- helpers -----------------------------------------------------------------
    @app.before_request
    def assign_request_id():
        # A new ID per request; an incoming X-Request-ID is not trusted (Q9). It goes in every
        # JSON log line and the trace metadata, so a CloudWatch line finds its LangSmith trace.
        g.request_id = uuid.uuid4().hex
        request_id.set(g.request_id)

    @app.after_request
    def send_request_id(response):
        if "request_id" in g:
            response.headers["X-Request-ID"] = g.request_id
        return response

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
                abort(400, "The form expired. Go back, reload the page and try again.")

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            # Re-read the user on every request, so disabling a user or changing a role
            # takes effect at once, not at their next sign-in.
            user = users.get(session.get("user", "")) if session.get("user") else None
            if user is None or user.disabled:
                session.clear()
                return redirect(url_for("login", next=request.path))
            g.user = user
            return view(*args, **kwargs)
        return wrapped

    def role_required(role):
        """After login_required: 403 unless the signed-in user has this role."""
        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                if g.user.role != role:
                    abort(403, f"This needs the {role} role.")
                return view(*args, **kwargs)
            return wrapped
        return decorator

    app.role_required = role_required  # used by the document routes
    app.login_required = login_required

    @app.context_processor
    def template_helpers():
        return {"csrf_token": csrf_token, "reviewer": session.get("user"), "role": session.get("role"),
                "priority_name": lambda p: PRIORITY_NAMES.get(p, "No priority (referral)") if p else "—",
                "status_label": lambda s: STATUS_LABELS.get(s, s.replace("_", " ").capitalize())}

    @app.errorhandler(404)
    def not_found(_):
        # In the app's layout, so the nav shows who is signed in (evidence 39). The same
        # page whether the thing doesn't exist or belongs to someone else.
        return render_template("not_found.html"), 404

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_):
        return render_template("submit.html", error="That upload is too large. Photos must be under 5 MB each.",
                               form={}, max_photos=MAX_PHOTOS), 413

    # ---- sign in -----------------------------------------------------------------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            try:
                user = users.authenticate(request.form.get("username", "")[:64], request.form.get("password", ""))
            except SignInFailed as exc:
                error = str(exc)
                app.logger.info(json.dumps({"event": "sign_in_failed"}))  # no username: it may be a typo of a password
            else:
                session.clear()  # no session fixation: nothing from before sign-in survives
                session["user"], session["role"] = user.username, user.role
                app.logger.info(json.dumps({"event": "signed_in", "user": user.username}))
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("submit"))
        return render_template("login.html", error=error)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ---- new report --------------------------------------------------------------
    @app.get("/")
    @login_required
    def submit():
        return render_template("submit.html", form={}, error=None, max_photos=MAX_PHOTOS)

    @app.post("/cases")
    @login_required
    def create_case():
        text = request.form.get("text", "")
        ref = request.form.get("property_ref", "").strip().upper()
        photos = [(f.filename or "photo", f.read()) for f in request.files.getlist("photos") if f and f.filename]
        reported_at = datetime.now(timezone.utc)
        result = runner(text, ref, photos, reported_at)

        if result.status in ("rejected", "not_a_repair"):
            # Nothing stored: the form comes back with the message and what was typed.
            return render_template("submit.html", error=result.message, form={"text": text, "property_ref": ref},
                                   max_photos=MAX_PHOTOS), 400
        case_id = new_case_id()
        store.save_case(case_id, text.strip(), ref, reported_at, photos, result)
        app.logger.info(json.dumps({"event": "case_created", "case": case_id, "status": result.status,
                                    "priority": (result.decision or {}).get("priority"),
                                    "cost_usd": result.total_cost_usd, "calls": len(result.calls)}))
        return redirect(url_for("case", case_id=case_id))

    # ---- case page and queue ------------------------------------------------------
    @app.get("/cases/<case_id>")
    @login_required
    def case(case_id):
        return render_case(case_id)

    def render_case(case_id):
        try:
            c = store.get(case_id)
        except CaseNotFound:
            abort(404)
        r = c["result"]
        wording = (decision_wording(r["decision"], r["deadlines"], datetime.fromisoformat(c["reported_at"]))
                   if r.get("decision") else None)
        passages = {p["id"]: p for p in r.get("passages", [])}
        return render_template("case.html", c=c, r=r, wording=wording, passages=passages,
                               home=properties.get(c["property_ref"], {}), open_statuses=OPEN,
                               priorities=sorted(PRIORITY_NAMES.items()))

    @app.get("/cases/<case_id>/photos/<int:n>")
    @login_required
    def photo(case_id, n):
        try:
            c = store.get(case_id)
            data = store.photo(c["photos"][n]["stored"])
        except (CaseNotFound, IndexError):
            abort(404)
        fmt = detect_image_format(data)
        if fmt is None:
            abort(404)
        return Response(data, mimetype=f"image/{fmt}", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/queue")
    @login_required
    def queue():
        show_all = request.args.get("all") == "1"
        cases = store.list_cases(None if show_all else OPEN)
        # Most urgent first: manual triage (no priority yet), then P1..P5, referrals, then oldest first.
        def urgency(c):
            p = c["priority"]
            rank = 0 if c["status"] == "manual_triage" else (p if p else 9)
            return (rank, c["created_at"])
        rows = [{"c": c, "deadline": short_deadline(c["result"].get("deadlines")),
                 "reasons": len(c["result"].get("review_reasons", []))} for c in sorted(cases, key=urgency)]
        return render_template("queue.html", rows=rows, show_all=show_all)

    # ---- reviewer decision --------------------------------------------------------
    @app.post("/cases/<case_id>/decision")
    @login_required
    def decide(case_id):
        action = request.form.get("action")
        reason = request.form.get("reason", "").strip()[:1000]
        priority = request.form.get("priority", type=int)
        try:
            c = store.get(case_id)
        except CaseNotFound:
            abort(404)
        if action == "approve" and c["status"] == "manual_triage":
            flash("There is no AI assessment to approve: set a priority and give a reason.", "error")
            return redirect(url_for("case", case_id=case_id))
        if action == "override" and (priority not in PRIORITY_NAMES or not reason):
            flash("To override, choose a priority and give a reason.", "error")
            return redirect(url_for("case", case_id=case_id))
        if action not in ("approve", "override"):
            abort(400)
        try:
            store.decide(case_id, action, g.user.username, priority if action == "override" else None, reason)
        except AlreadyDecided:
            flash("This case was already decided, so your decision was not saved. The decision below stands.",
                  "error")
            return render_case(case_id), 409
        app.logger.info(json.dumps({"event": "case_decided", "case": case_id, "action": action,
                                    "reviewer": g.user.username}))
        flash("Approved." if action == "approve" else "Override saved.", "ok")
        return redirect(url_for("case", case_id=case_id))

    # ---- documents (R2, R6): everyone views, editors change ---------------------------
    if documents is not None:
        register_document_routes(app, documents, worker, login_required, role_required)

    # ---- policy assistant (F4, R3): every signed-in user, their own threads only --------
    if assistant is not None:
        from app.web_assistant import register_assistant_routes
        register_assistant_routes(app, assistant, login_required)

    @app.get("/health")
    def health():
        # The image tag, so the deploy script can tell the new version is the one serving.
        return {"ok": True, "version": os.environ.get("APP_VERSION", "dev")}

    return app


def create_default_app() -> Flask:
    """The real app: Bedrock, Knowledge Base, Guardrail, and a local store (DynamoDB on AWS: Day 5)."""
    from app.bedrock import Bedrock
    from app.guard import Guardrails
    from app.kb import PolicySearch, resolve_kb_id
    from app.pipeline import run_case
    from app.store import DynamoStore, LocalStore

    from app import tracing
    tracing.configure(config.TRACING, config.LANGSMITH_PROJECT)   # refuses unsafe settings (F3)
    properties = {p["property_ref"]: p for p in json.loads(Path(config.PROPERTIES_FILE).read_text(encoding="utf-8"))}
    bedrock = Bedrock()
    # Retrieval (F1, F13): our index with filters and rerank, or the Project 2 Knowledge
    # Base until the triage regression passes on the new index (test plan O13).
    if config.RETRIEVAL == "kb":
        kb_id = resolve_kb_id()
        search_factory = lambda **_: PolicySearch(kb_id=kb_id)  # noqa: E731
    else:
        from app.retrieval import CONFIGS, default_search_factory
        search_factory = default_search_factory(CONFIGS[config.RETRIEVAL], bedrock)
    guard = Guardrails()

    def runner(text, ref, photos, reported_at):
        return run_case(bedrock, text, ref, photos, reported_at, properties,
                        search_factory=search_factory, guard=guard)

    if config.STORE == "dynamodb":
        store = DynamoStore(config.CASES_TABLE, config.UPLOADS_BUCKET)
    else:
        store = LocalStore(config.LOCAL_STORE_DIR)
    users = UserStore(config.USERS_DB)  # DynamoDB with the deployment
    # Documents page (R2, R6): one background thread processes uploads (F10); a queue and a
    # separate worker would be the production design.
    from concurrent.futures import ThreadPoolExecutor

    from app.assistant import Assistant, MemoryStore
    from app.ingest.service import default_document_service
    from app.retrieval import IMPROVED
    from app.retrieval import default_search_factory as our_index
    # The assistant always searches our index (it has no Knowledge Base mode).
    assistant = Assistant(MemoryStore(config.ASSISTANT_DB), bedrock,
                          search_factory if config.RETRIEVAL == "improved" else our_index(IMPROVED, bedrock))
    return create_app(store, runner, properties, users,
                      secret_key=os.environ.get("FLASK_SECRET_KEY") or secret_key_parameter(),
                      documents=default_document_service(), worker=ThreadPoolExecutor(max_workers=1),
                      assistant=assistant)


def secret_key_parameter() -> str | None:
    """A session key shared by all gunicorn workers on AWS (SSM); None locally = a random key per start."""
    if config.STORE != "dynamodb":
        return None
    import boto3
    ssm = boto3.client("ssm", region_name=config.AWS_REGION)
    return ssm.get_parameter(Name=config.SECRET_KEY_PARAMETER, WithDecryption=True)["Parameter"]["Value"]
