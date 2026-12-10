"""PostgreSQL-backed session store using psycopg3 connection pooling."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from src.storage.session_store import SessionState

logger = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    namespace  TEXT NOT NULL,
    api_key    TEXT,
    manifest   JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_seen  DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_last_seen ON sessions (last_seen);
"""


class PostgresSessionStore:
    """Persistent, multi-worker-safe SessionStore backed by PostgreSQL."""

    def __init__(self, database_url: str, pool: Any | None = None) -> None:
        if pool is not None:
            self._pool = pool
        else:
            try:
                from psycopg_pool import ConnectionPool
            except ImportError as exc:
                raise ImportError(
                    "psycopg and psycopg-pool are required for PostgresSessionStore. "
                    "Run: pip install -r requirements.txt"
                ) from exc
            self._pool = ConnectionPool(conninfo=database_url, min_size=1, max_size=10, open=True)

    def init_schema(self) -> None:
        """Create the sessions table and index if they do not exist."""
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(SCHEMA_SQL)
            conn.commit()

    def get_or_create(
        self,
        session_id: str,
        namespace: str,
        now: float | None = None,
    ) -> SessionState:
        current_time = time.time() if now is None else now
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sessions (session_id, namespace, api_key, manifest, last_seen)
                    VALUES (%s, %s, NULL, '{}'::jsonb, %s)
                    ON CONFLICT (session_id) DO UPDATE
                        SET last_seen = EXCLUDED.last_seen
                    RETURNING namespace, api_key, manifest, last_seen;
                    """,
                    (session_id, namespace, current_time),
                )
                row = cur.fetchone()
            conn.commit()

        return SessionState(
            namespace=row[0],
            api_key=row[1],
            manifest=dict(row[2] or {}),
            last_seen=float(row[3]),
        )

    def save(self, session_id: str, state: SessionState) -> None:
        from psycopg.types.json import Jsonb

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sessions (session_id, namespace, api_key, manifest, last_seen)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (session_id) DO UPDATE
                        SET namespace = EXCLUDED.namespace,
                            api_key   = EXCLUDED.api_key,
                            manifest  = EXCLUDED.manifest,
                            last_seen = EXCLUDED.last_seen;
                    """,
                    (
                        session_id,
                        state.namespace,
                        state.api_key,
                        Jsonb(state.manifest),
                        state.last_seen,
                    ),
                )
            conn.commit()

    def cleanup_expired(
        self,
        ttl_seconds: int,
        on_expire: Callable[[SessionState], None],
        now: float | None = None,
    ) -> None:
        current_time = time.time() if now is None else now
        cutoff = current_time - ttl_seconds

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT session_id, namespace, api_key, manifest, last_seen
                    FROM sessions
                    WHERE last_seen < %s;
                    """,
                    (cutoff,),
                )
                expired_rows = cur.fetchall()

            for session_id, namespace, api_key, manifest, last_seen in expired_rows:
                state = SessionState(
                    namespace=namespace,
                    api_key=api_key,
                    manifest=dict(manifest or {}),
                    last_seen=float(last_seen),
                )
                if not state.manifest:
                    with conn.cursor() as cur:
                        cur.execute("DELETE FROM sessions WHERE session_id = %s;", (session_id,))
                    conn.commit()
                    continue

                try:
                    on_expire(state)
                except Exception:
                    logger.exception("Could not clean up expired Postgres session namespace")
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE sessions SET last_seen = %s WHERE session_id = %s;",
                            (current_time, session_id),
                        )
                    conn.commit()
                else:
                    with conn.cursor() as cur:
                        cur.execute("DELETE FROM sessions WHERE session_id = %s;", (session_id,))
                    conn.commit()

    def ping(self) -> bool:
        """Verify database connectivity for readiness checks."""
        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")
            return True
        except Exception:
            logger.exception("PostgreSQL readiness ping failed")
            return False

    def close(self) -> None:
        """Close the underlying connection pool."""
        self._pool.close()

