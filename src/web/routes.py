"""Primary web routes for document upload and research Q&A."""

import logging
import os
import secrets
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

from src.ingestion import ingest_file
from src.summarizer import answer_query

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md"}
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_FILES_PER_UPLOAD = 5
MAX_QUESTION_LENGTH = 2000
COLLABORATION_URL = (
    "https://github.com/HarshavardhanKakarla/Research-Buddy/issues/new"
    "?template=collaboration.yml"
)

web_bp = Blueprint("web", __name__)


def _validate_csrf() -> None:
    submitted = request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    if not submitted or not secrets.compare_digest(submitted, expected):
        abort(400, description="The form expired. Reload the page and try again.")


@web_bp.get("/")
def index():
    return render_template(
        "index.html",
        api_key_set=bool(g.session_state.api_key),
        documents=g.session_state.manifest,
        result=None,
        collaboration_url=COLLABORATION_URL,
        csrf_token=session["csrf_token"],
    )


@web_bp.post("/api-key")
def set_api_key():
    _validate_csrf()
    api_key = request.form.get("api_key", "").strip()
    if not api_key or len(api_key) > 500 or any(ord(char) < 32 for char in api_key):
        flash("Enter a valid OpenAI API key.", "error")
    else:
        g.session_state.api_key = api_key
        current_app.extensions["session_store"].save(session["session_id"], g.session_state)
        flash(
            "Your key is set for this browser session. It is not stored in your browser cookie.",
            "success",
        )
    return redirect(url_for("web.index"))


@web_bp.post("/api-key/clear")
def clear_api_key():
    _validate_csrf()
    g.session_state.api_key = None
    current_app.extensions["session_store"].save(session["session_id"], g.session_state)
    flash("Your API key has been cleared from this session.", "success")
    return redirect(url_for("web.index"))


@web_bp.post("/upload")
def upload():
    _validate_csrf()
    if not g.session_state.api_key:
        flash("Add your OpenAI API key for this session before uploading documents.", "error")
        return redirect(url_for("web.index"))

    files = [item for item in request.files.getlist("documents") if item.filename]
    if not files:
        flash("Choose at least one PDF, TXT, or Markdown file.", "error")
        return redirect(url_for("web.index"))
    if len(files) > MAX_FILES_PER_UPLOAD:
        flash(f"Upload no more than {MAX_FILES_PER_UPLOAD} files at once.", "error")
        return redirect(url_for("web.index"))

    settings = current_app.extensions["settings"]
    session_settings = replace(settings, openai_api_key=g.session_state.api_key)

    for uploaded in files:
        filename = secure_filename(uploaded.filename or "")
        extension = Path(filename).suffix.lower()
        if not filename or extension not in ALLOWED_EXTENSIONS:
            flash("Only PDF, TXT, and Markdown files are supported.", "error")
            continue

        try:
            content = uploaded.stream.read(MAX_UPLOAD_BYTES + 1)
            if len(content) > MAX_UPLOAD_BYTES:
                flash(f"{filename} exceeds the 16 MB upload limit.", "error")
                continue
            with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as temp_file:
                temp_file.write(content)
                temp_path = temp_file.name
            try:
                outcome = ingest_file(
                    temp_path,
                    session_settings,
                    namespace=g.namespace,
                    manifest=g.session_state.manifest,
                    source_name=filename,
                )
            finally:
                os.unlink(temp_path)
            current_app.extensions["session_store"].save(session["session_id"], g.session_state)
            flash(
                f"{filename}: {outcome['status']} ({outcome['chunks']} chunks).",
                "success",
            )
        except Exception:
            logger.exception("Document ingestion failed for %s", filename)
            flash(
                f"Could not ingest {filename}. Check the server logs and API configuration.",
                "error",
            )
    return redirect(url_for("web.index"))


@web_bp.post("/ask")
def ask():
    _validate_csrf()
    api_key = g.session_state.api_key
    if not api_key:
        flash("Add your OpenAI API key for this session before asking a question.", "error")
        return redirect(url_for("web.index"))

    question = request.form.get("question", "").strip()
    mode = request.form.get("mode", "auto")
    section = request.form.get("section", "any")
    source = request.form.get("source", "all")
    valid_modes = {"auto", "bullets", "comparison", "pros_cons"}
    valid_sections = {
        "any", "abstract", "introduction", "methods", "results",
        "discussion", "comparison", "conclusion",
    }
    documents = g.session_state.manifest
    if not question or len(question) > MAX_QUESTION_LENGTH:
        flash("Enter a question of 1–2,000 characters.", "error")
        return redirect(url_for("web.index"))
    if mode not in valid_modes or section not in valid_sections:
        abort(400, description="Invalid answer style or section.")
    if source != "all" and source not in documents:
        abort(400, description="That document is not available in this session.")
    if not documents:
        flash("Upload at least one document before asking a question.", "error")
        return redirect(url_for("web.index"))

    rag_start = time.perf_counter()
    try:
        settings = current_app.extensions["settings"]
        session_settings = replace(settings, openai_api_key=api_key)
        result = answer_query(
            question,
            session_settings,
            mode=mode,
            source=None if source == "all" else source,
            section=None if section == "any" else section,
            namespace=g.namespace,
        )
    except Exception:
        current_app.extensions["metrics"].record_rag_query(
            round((time.perf_counter() - rag_start) * 1000, 2),
            success=False,
        )
        logger.exception("Research query failed")
        flash("The query could not be completed. Check the server logs and API configuration.", "error")
        return redirect(url_for("web.index"))

    current_app.extensions["metrics"].record_rag_query(
        round((time.perf_counter() - rag_start) * 1000, 2),
        success=True,
    )

    return render_template(
        "index.html",
        api_key_set=True,
        documents=documents,
        result=result.model_dump(),
        collaboration_url=COLLABORATION_URL,
        csrf_token=session["csrf_token"],
        selected_mode=mode,
        selected_section=section,
        selected_source=source,
        previous_question=question,
    )

