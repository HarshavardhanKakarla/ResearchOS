"""Flask application factory for Research Buddy."""

import hashlib
import logging
import os
import secrets
import time
import uuid
from datetime import timedelta

from flask import Flask, flash, g, redirect, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from src.config import get_settings
from src.ingestion import delete_namespace
from src.monitoring import MetricsRegistry, configure_logging
from src.storage import (
    EvalStore,
    InMemoryEvalStore,
    InMemorySessionStore,
    PostgresEvalStore,
    PostgresSessionStore,
    SessionStore,
)
from src.web import evals_bp, health_bp, web_bp
from src.web.routes import MAX_UPLOAD_BYTES

SESSION_TTL_SECONDS = 12 * 60 * 60
logger = logging.getLogger(__name__)


def create_app(
    session_store: SessionStore | None = None,
    eval_store: EvalStore | None = None,
) -> Flask:
    configure_logging()
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config.update(
        SECRET_KEY=os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32),
        MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES + 1024 * 1024,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() == "true",
    )

    settings = get_settings()
    if session_store is not None:
        store = session_store
    elif settings.database_url:
        store = PostgresSessionStore(settings.database_url)
        store.init_schema()
    else:
        store = InMemorySessionStore()
    if eval_store is not None:
        evaluations = eval_store
    elif settings.database_url:
        evaluations = PostgresEvalStore(settings.database_url)
        evaluations.init_schema()
    else:
        evaluations = InMemoryEvalStore()

    app.extensions["settings"] = settings
    app.extensions["session_store"] = store
    app.extensions["eval_store"] = evaluations
    metrics = MetricsRegistry()
    app.extensions["metrics"] = metrics

    @app.before_request
    def bind_session():
        g.request_start = time.perf_counter()
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]

        store.cleanup_expired(
            SESSION_TTL_SECONDS,
            on_expire=lambda state: delete_namespace(settings, state.namespace),
        )

        session_id = session.get("session_id")
        if not session_id:
            session_id = secrets.token_urlsafe(32)
            session["session_id"] = session_id
        session.permanent = True
        session.setdefault("csrf_token", secrets.token_urlsafe(32))

        namespace = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]
        g.session_state = store.get_or_create(session_id, namespace)
        g.namespace = namespace

    @app.after_request
    def set_security_headers(response):
        start = getattr(g, "request_start", None)
        duration_ms = round((time.perf_counter() - start) * 1000, 2) if start is not None else 0.0
        request_id = getattr(g, "request_id", None)
        if request_id:
            response.headers["X-Request-ID"] = request_id
        metrics.record_request(request.endpoint or request.path, response.status_code, duration_ms)
        logger.info(
            "http_request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )

        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.errorhandler(413)
    def upload_too_large(_error):
        flash("The request is too large. Each uploaded file must be 16 MB or smaller.", "error")
        return redirect(url_for("web.index")), 413

    app.register_blueprint(health_bp)
    app.register_blueprint(web_bp)
    app.register_blueprint(evals_bp)
    return app


app = create_app()


if __name__ == "__main__":
    app.run()
