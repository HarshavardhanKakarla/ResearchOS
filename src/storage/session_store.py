"""Session state abstraction and in-memory implementation."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

logger = logging.getLogger(__name__)


@dataclass
class SessionState:
    """Per-browser-session state kept out of signed cookies."""

    namespace: str
    api_key: str | None = None
    manifest: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_seen: float = field(default_factory=time.time)


class SessionStore(Protocol):
    """Persistence seam for per-session state (in-memory now, PostgreSQL later)."""

    def get_or_create(
        self,
        session_id: str,
        namespace: str,
        now: float | None = None,
    ) -> SessionState:
        """Return existing session state or initialize a new one."""
        ...

    def save(self, session_id: str, state: SessionState) -> None:
        """Persist changes made to an existing session state."""
        ...

    def cleanup_expired(
        self,
        ttl_seconds: int,
        on_expire: Callable[[SessionState], None],
        now: float | None = None,
    ) -> None:
        """Evict sessions older than ttl_seconds, invoking on_expire when documents exist."""
        ...


class InMemorySessionStore:
    """Process-local session store for single-worker development and testing."""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}

    def get_or_create(
        self,
        session_id: str,
        namespace: str,
        now: float | None = None,
    ) -> SessionState:
        current_time = time.time() if now is None else now
        state = self._sessions.get(session_id)
        if state is None:
            state = SessionState(namespace=namespace, last_seen=current_time)
            self._sessions[session_id] = state
        else:
            state.last_seen = current_time
        return state

    def save(self, session_id: str, state: SessionState) -> None:
        self._sessions[session_id] = state

    def cleanup_expired(
        self,
        ttl_seconds: int,
        on_expire: Callable[[SessionState], None],
        now: float | None = None,
    ) -> None:
        current_time = time.time() if now is None else now
        expired_ids = [
            session_id
            for session_id, state in self._sessions.items()
            if current_time - state.last_seen > ttl_seconds
        ]
        for session_id in expired_ids:
            state = self._sessions[session_id]
            if not state.manifest:
                del self._sessions[session_id]
                continue
            try:
                on_expire(state)
            except Exception:
                logger.exception("Could not clean up expired session namespace")
                state.last_seen = current_time
            else:
                del self._sessions[session_id]

