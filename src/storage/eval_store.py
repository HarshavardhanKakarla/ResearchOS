"""Storage abstraction for RAG evaluation runs (in-memory and PostgreSQL)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

logger = logging.getLogger(__name__)

EVAL_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS eval_runs (
    id              SERIAL PRIMARY KEY,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    model           TEXT NOT NULL,
    passed          BOOLEAN NOT NULL,
    mean_quality    DOUBLE PRECISION NOT NULL,
    evidence_recall DOUBLE PRECISION NOT NULL,
    total_cases     INTEGER NOT NULL,
    report          JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_eval_runs_created_at ON eval_runs (created_at DESC);
"""


@dataclass
class EvalRunRecord:
    """Summary and full report of a single RAG evaluation run."""

    run_id: int
    created_at: str
    model: str
    passed: bool
    mean_quality: float
    evidence_recall: float
    total_cases: int
    report: dict[str, Any]


class EvalStore(Protocol):
    """Persistence seam for RAG evaluation run history."""

    def save_run(self, report: dict[str, Any]) -> EvalRunRecord:
        ...

    def list_runs(self, limit: int = 20) -> list[EvalRunRecord]:
        ...


def _extract_summary(report: dict[str, Any]) -> tuple[str, bool, float, float, int]:
    metrics = report.get("metrics") or {}
    cases = report.get("cases") or []
    return (
        str(report.get("model", "unknown")),
        bool(report.get("passed", False)),
        float(metrics.get("mean_quality", 0.0)),
        float(metrics.get("evidence_recall", 0.0)),
        len(cases),
    )


class InMemoryEvalStore:
    """Process-local evaluation store for development and unit tests."""

    def __init__(self) -> None:
        self._runs: list[EvalRunRecord] = []
        self._next_id = 1

    def save_run(self, report: dict[str, Any]) -> EvalRunRecord:
        model, passed, mean_quality, evidence_recall, total_cases = _extract_summary(report)
        record = EvalRunRecord(
            run_id=self._next_id,
            created_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            model=model,
            passed=passed,
            mean_quality=mean_quality,
            evidence_recall=evidence_recall,
            total_cases=total_cases,
            report=report,
        )
        self._next_id += 1
        self._runs.insert(0, record)
        return record

    def list_runs(self, limit: int = 20) -> list[EvalRunRecord]:
        return self._runs[:limit]


class PostgresEvalStore:
    """PostgreSQL-backed evaluation store."""

    def __init__(self, database_url: str, pool: Any | None = None) -> None:
        if pool is not None:
            self._pool = pool
        else:
            from psycopg_pool import ConnectionPool

            self._pool = ConnectionPool(conninfo=database_url, min_size=1, max_size=5, open=True)

    def init_schema(self) -> None:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(EVAL_SCHEMA_SQL)
            conn.commit()

    def save_run(self, report: dict[str, Any]) -> EvalRunRecord:
        from psycopg.types.json import Jsonb

        model, passed, mean_quality, evidence_recall, total_cases = _extract_summary(report)
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO eval_runs (model, passed, mean_quality, evidence_recall, total_cases, report)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, TO_CHAR(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI "UTC"');
                    """,
                    (model, passed, mean_quality, evidence_recall, total_cases, Jsonb(report)),
                )
                row = cur.fetchone()
            conn.commit()

        return EvalRunRecord(
            run_id=int(row[0]),
            created_at=str(row[1]),
            model=model,
            passed=passed,
            mean_quality=mean_quality,
            evidence_recall=evidence_recall,
            total_cases=total_cases,
            report=report,
        )

    def list_runs(self, limit: int = 20) -> list[EvalRunRecord]:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id,
                           TO_CHAR(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI "UTC"'),
                           model, passed, mean_quality, evidence_recall, total_cases, report
                    FROM eval_runs
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s;
                    """,
                    (limit,),
                )
                rows = cur.fetchall()

        return [
            EvalRunRecord(
                run_id=int(row[0]),
                created_at=str(row[1]),
                model=str(row[2]),
                passed=bool(row[3]),
                mean_quality=float(row[4]),
                evidence_recall=float(row[5]),
                total_cases=int(row[6]),
                report=dict(row[7] or {}),
            )
            for row in rows
        ]

