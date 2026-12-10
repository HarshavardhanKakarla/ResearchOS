"""Health, readiness, and metrics endpoints."""

from flask import Blueprint, current_app

health_bp = Blueprint("health", __name__)


@health_bp.get("/healthz")
def health():
    return {"status": "ok"}


@health_bp.get("/readyz")
def ready():
    store = current_app.extensions.get("session_store")
    ping = getattr(store, "ping", None)
    if callable(ping):
        if not ping():
            return {"status": "unavailable", "database": "error"}, 503
        return {"status": "ready", "database": "ok"}
    return {"status": "ready", "database": "in_memory"}


@health_bp.get("/metrics")
def metrics():
    registry = current_app.extensions["metrics"]
    return registry.snapshot()
