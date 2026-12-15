"""The Documents page (R2, R6): everyone signed in views; editors change (F5 roles).

  GET  /documents                      list: active, then archived; upload form for editors
  POST /documents                      editor: upload a PDF or DOCX (processed in the background)
  GET  /documents/<doc_id>             labels (llm or human), history, processing log, state
  POST /documents/<doc_id>/replace     editor: new version (processed in the background)
  POST /documents/<doc_id>/labels      editor: correct labels (fixed vocabulary only)
  POST /documents/<doc_id>/archive     editor
  POST /documents/<doc_id>/restore     editor
  POST /documents/<doc_id>/delete      editor: needs the doc_id typed to confirm

Upload checks happen before any work is queued: a file is chosen, its name ends .pdf or
.docx, it is not empty and is at most 10 MB; the content then decides the type (H9).
Every change writes one JSON log line with the user and doc_id, never document text.
"""
from __future__ import annotations

import json
from pathlib import Path

from flask import abort, flash, g, redirect, render_template, request, url_for

from app.ingest.labels import MULTI, SINGLE

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
ALLOWED_SUFFIXES = (".pdf", ".docx")


def register_document_routes(app, service, worker, login_required, role_required):
    app.config.setdefault("NAV", set()).add("documents")

    def log(event: str, doc_id: str | None, outcome: str) -> None:
        app.logger.info(json.dumps({"event": event, "user": g.user.username, "doc_id": doc_id,
                                    "outcome": outcome}))

    def run_in_background(doc_id: str) -> None:
        def job():
            try:
                service.finish(doc_id)
            except Exception:  # finish() records its own failures; this is a last resort
                app.logger.exception(json.dumps({"event": "document_worker_error", "doc_id": doc_id}))
        worker.submit(job)

    def checked_upload():
        """(data, filename) or None after flashing why the upload was refused."""
        f = request.files.get("file")
        if f is None or not f.filename:
            flash("Choose a PDF or Word (.docx) file to upload.", "error")
            return None
        name = Path(f.filename).name
        if not name.lower().endswith(ALLOWED_SUFFIXES):
            flash("Only PDF and Word (.docx) files can be uploaded.", "error")
            return None
        data = f.read(MAX_DOCUMENT_BYTES + 1)
        if not data:
            flash("That file is empty.", "error")
            return None
        if len(data) > MAX_DOCUMENT_BYTES:
            flash("Documents must be 10 MB or smaller.", "error")
            return None
        return data, name

    def show(result) -> None:
        flash(result.message, "error" if result.outcome == "failed" else "ok")

    # ---- views ---------------------------------------------------------------------

    @app.get("/documents")
    @login_required
    def documents():
        docs = service.registry.all()
        category = request.args.get("category", "")
        if category not in SINGLE["category"]:
            category = ""   # anything else shows every document
        if category:
            docs = [d for d in docs if d.labels.category == category]
        return render_template("documents.html", category=category, categories=SINGLE["category"],
                               active=[d for d in docs if d.status != "archived"],
                               archived=[d for d in docs if d.status == "archived"],
                               can_edit=g.user.role == "editor")

    @app.get("/documents/<doc_id>")
    @login_required
    def document(doc_id):
        meta = service.registry.get(doc_id)
        if meta is None:
            abort(404)
        return render_template("document.html", d=meta, history=service.registry.history(doc_id),
                               can_edit=g.user.role == "editor", single=SINGLE, multi=MULTI)

    # ---- editor actions --------------------------------------------------------------

    @app.post("/documents")
    @login_required
    @role_required("editor")
    def upload_document():
        checked = checked_upload()
        if checked is None:
            return redirect(url_for("documents"))
        result = service.start_upload(*checked, g.user.username)
        if result.outcome == "queued":
            run_in_background(result.doc_id)
        log("document_uploaded", result.doc_id, result.outcome)
        show(result)
        return redirect(url_for("document", doc_id=result.doc_id) if result.doc_id else url_for("documents"))

    @app.post("/documents/<doc_id>/replace")
    @login_required
    @role_required("editor")
    def replace_document(doc_id):
        checked = checked_upload()
        if checked is None:
            return redirect(url_for("document", doc_id=doc_id))
        result = service.start_replace(doc_id, *checked, g.user.username)
        if result.outcome == "queued":
            run_in_background(doc_id)
        log("document_replaced", doc_id, result.outcome)
        show(result)
        return redirect(url_for("document", doc_id=result.doc_id or doc_id))

    @app.post("/documents/<doc_id>/labels")
    @login_required
    @role_required("editor")
    def correct_labels(doc_id):
        meta = service.registry.get(doc_id)
        if meta is None:
            abort(404)
        current = meta.labels.model_dump()
        wanted = {f: request.form.get(f, "") for f in SINGLE}
        wanted |= {f: request.form.getlist(f) for f in MULTI}
        # Check every value first, so a bad post changes nothing at all.
        for field, value in wanted.items():
            allowed = SINGLE.get(field) or MULTI[field]
            values = value if isinstance(value, list) else [value]
            if any(v not in allowed for v in values):
                abort(400, f"{field}: value not in the vocabulary")
        changed = [f for f, v in wanted.items() if v != current[f]]
        for field in changed:
            result = service.correct(doc_id, field, wanted[field], g.user.username)
            if result.outcome == "failed":  # e.g. the document is still processing: nothing was changed
                log("document_labels_corrected", doc_id, result.outcome)
                show(result)
                return redirect(url_for("document", doc_id=doc_id))
        log("document_labels_corrected", doc_id, ",".join(changed) or "no change")
        flash(f"Corrected: {', '.join(changed)}." if changed else "No label changed.", "ok")
        return redirect(url_for("document", doc_id=doc_id))

    def status_action(doc_id, method, event):
        result = getattr(service, method)(doc_id, g.user.username)
        if result.outcome == "failed" and service.registry.get(doc_id) is None:
            abort(404)
        log(event, doc_id, result.outcome)
        show(result)
        return redirect(url_for("document", doc_id=doc_id))

    @app.post("/documents/<doc_id>/archive")
    @login_required
    @role_required("editor")
    def archive_document(doc_id):
        return status_action(doc_id, "archive", "document_archived")

    @app.post("/documents/<doc_id>/restore")
    @login_required
    @role_required("editor")
    def restore_document(doc_id):
        return status_action(doc_id, "restore", "document_restored")

    @app.post("/documents/<doc_id>/delete")
    @login_required
    @role_required("editor")
    def delete_document(doc_id):
        if service.registry.get(doc_id) is None:
            abort(404)
        typed = request.form.get("confirm", "")
        if typed.strip().lower() != doc_id:  # IDs are lower-case slugs; ignore case and spaces
            shown = f" You typed '{typed.strip()[:80]}'." if typed.strip() else " The box was empty."
            flash(f"Not deleted. Type the document ID ({doc_id}) in the box next to Delete to confirm.{shown}",
                  "error")
            return redirect(url_for("document", doc_id=doc_id))
        result = service.delete(doc_id, g.user.username)
        log("document_deleted", doc_id, result.outcome)
        show(result)
        return redirect(url_for("documents"))
