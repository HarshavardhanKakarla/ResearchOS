"""Web blueprints for Research Buddy."""

from src.web.evals import evals_bp
from src.web.health import health_bp
from src.web.routes import web_bp

__all__ = ["evals_bp", "health_bp", "web_bp"]

