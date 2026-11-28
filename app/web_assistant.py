"""The policy assistant page (F4, R3) and settings. Every signed-in user; officers and editors alike.

  GET  /assistant                  your threads and a box for a new question
  POST /assistant                  ask a new question (starts a thread)
  GET  /assistant/<thread_id>      a thread: questions, answers, sources (404 if not yours)
  POST /assistant/<thread_id>      a follow-up question (404 if not yours)
  GET  /settings                   preferences
  POST /settings                   save preferences
  POST /settings/clear-memory      delete your threads and summaries (preferences stay)

Log lines carry the user, thread and cost, never the question or answer text.
"""
from __future__ import annotations

import json

from flask import abort, flash, g, redirect, render_template, request, url_for

from app.assistant import LENGTHS, Preferences, QuestionRefused, ThreadNotFound
from app.bedrock import BedrockError


def register_assistant_routes(app, assistant, login_required):
    app.config.setdefault("NAV", set()).add("assistant")
    store = assistant.store

    def log(event: str, **fields) -> None:
        app.logger.info(json.dumps({"event": event, "user": g.user.username, **fields}))

    def thread_or_404(tid):
        try:
            return store.thread(g.user.username, tid), store.turns(g.user.username, tid)
        except ThreadNotFound:
            abort(404)

    def ask(tid):
        question = request.form.get("question", "")
        try:
            tid, turn = assistant.ask(g.user.username, question, tid)
        except QuestionRefused as exc:
            flash(str(exc), "error")
            return redirect(url_for("assistant_thread", thread_id=tid) if tid else url_for("assistant_home"))
        except ThreadNotFound:
            abort(404)
        except BedrockError:
            app.logger.exception(json.dumps({"event": "assistant_error", "user": g.user.username}))
            flash("The assistant could not answer just now. Try again in a minute.", "error")
            return redirect(url_for("assistant_thread", thread_id=tid) if tid else url_for("assistant_home"))
        log("assistant_answer", thread=tid, cost_usd=turn["cost_usd"], not_covered=turn["not_covered"])
        return redirect(url_for("assistant_thread", thread_id=tid))

    @app.get("/assistant")
    @login_required
    def assistant_home():
        return render_template("assistant.html", threads=store.threads(g.user.username), thread=None, turns=[])

    @app.post("/assistant")
    @login_required
    def assistant_new():
        return ask(None)

    @app.get("/assistant/<thread_id>")
    @login_required
    def assistant_thread(thread_id):
        thread, turns = thread_or_404(thread_id)
        return render_template("assistant.html", threads=store.threads(g.user.username), thread=thread, turns=turns)

    @app.post("/assistant/<thread_id>")
    @login_required
    def assistant_follow_up(thread_id):
        thread_or_404(thread_id)
        return ask(thread_id)

    @app.get("/settings")
    @login_required
    def settings():
        return render_template("settings.html", prefs=store.preferences(g.user.username), lengths=LENGTHS)

    @app.post("/settings")
    @login_required
    def save_settings():
        length = request.form.get("length", "")
        if length not in LENGTHS:
            abort(400, "Unknown answer length.")
        store.set_preferences(g.user.username, Preferences(length=length,
                                                           page_numbers=request.form.get("page_numbers") == "on"))
        log("preferences_saved")
        flash("Preferences saved.", "ok")
        return redirect(url_for("settings"))

    @app.post("/settings/clear-memory")
    @login_required
    def clear_memory():
        n = store.clear_memory(g.user.username)
        log("memory_cleared", threads=n)
        flash(f"Memory cleared: {n} thread{'s' if n != 1 else ''} deleted. Your preferences are kept.", "ok")
        return redirect(url_for("settings"))
