"""RAG evaluation dashboard routes."""

import logging
import os
import secrets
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

from evals.run import run_evaluation
from src.web.routes import COLLABORATION_URL

logger = logging.getLogger(__name__)
DEFAULT_DATASET_PATH = Path("evals/dataset.json")

evals_bp = Blueprint("evals", __name__)


def _validate_csrf() -> None:
    submitted = request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    if not submitted or not secrets.compare_digest(submitted, expected):
        abort(400, description="The form expired. Reload the page and try again.")


@evals_bp.get("/evals")
def dashboard():
    eval_store = current_app.extensions["eval_store"]
    runs = eval_store.list_runs(limit=20)
    latest = runs[0] if runs else None
    has_key = bool(g.session_state.api_key or os.getenv("OPENAI_API_KEY"))
    return render_template(
        "evals.html",
        runs=runs,
        latest=latest,
        api_key_set=has_key,
        csrf_token=session["csrf_token"],
        collaboration_url=COLLABORATION_URL,
    )


@evals_bp.post("/evals/run")
def trigger_run():
    _validate_csrf()
    api_key = g.session_state.api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        flash("Set an OpenAI API key in the workspace before running evaluations.", "error")
        return redirect(url_for("evals.dashboard"))

    try:
        settings = current_app.extensions["settings"]
        eval_settings = replace(settings, openai_api_key=api_key)
        report = run_evaluation(DEFAULT_DATASET_PATH, eval_settings)
        record = current_app.extensions["eval_store"].save_run(report)
        status_label = "PASSED" if record.passed else "BELOW THRESHOLD"
        flash(
            f"Evaluation #{record.run_id} finished ({status_label}): "
            f"quality {record.mean_quality:.2f}/5, recall {record.evidence_recall * 100:.0f}%.",
            "success" if record.passed else "error",
        )
    except Exception:
        logger.exception("RAG evaluation run failed")
        flash("Evaluation run failed. Check server logs and API configuration.", "error")

    return redirect(url_for("evals.dashboard"))


@evals_bp.get("/api/evals")
def list_evals_json():
    eval_store = current_app.extensions["eval_store"]
    runs = eval_store.list_runs(limit=20)
    return {
        "runs": [
            {
                "run_id": run.run_id,
                "created_at": run.created_at,
                "model": run.model,
                "passed": run.passed,
                "mean_quality": run.mean_quality,
                "evidence_recall": run.evidence_recall,
                "total_cases": run.total_cases,
            }
            for run in runs
        ]
    }

