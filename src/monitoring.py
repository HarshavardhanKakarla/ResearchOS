"""Structured JSON logging and lightweight in-process metrics."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict
from typing import Any


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON for container log aggregation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "method", "path", "status", "duration_ms"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logger with JSON output if no custom handler is attached."""
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)


class MetricsRegistry:
    """Thread-safe in-process counters and latency summaries."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._requests_total = 0
        self._errors_total = 0
        self._by_endpoint: dict[str, int] = defaultdict(int)
        self._duration_sum_ms = 0.0
        self._duration_max_ms = 0.0
        self._rag_queries_total = 0
        self._rag_errors_total = 0
        self._rag_duration_sum_ms = 0.0

    def record_request(self, endpoint: str, status_code: int, duration_ms: float) -> None:
        with self._lock:
            self._requests_total += 1
            if status_code >= 500:
                self._errors_total += 1
            self._by_endpoint[endpoint or "unknown"] += 1
            self._duration_sum_ms += duration_ms
            if duration_ms > self._duration_max_ms:
                self._duration_max_ms = duration_ms

    def record_rag_query(self, duration_ms: float, success: bool) -> None:
        with self._lock:
            self._rag_queries_total += 1
            if not success:
                self._rag_errors_total += 1
            self._rag_duration_sum_ms += duration_ms

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            avg_ms = (
                round(self._duration_sum_ms / self._requests_total, 2)
                if self._requests_total
                else 0.0
            )
            rag_avg_ms = (
                round(self._rag_duration_sum_ms / self._rag_queries_total, 2)
                if self._rag_queries_total
                else 0.0
            )
            return {
                "uptime_seconds": round(time.time() - self._started_at, 2),
                "requests_total": self._requests_total,
                "errors_total": self._errors_total,
                "avg_request_duration_ms": avg_ms,
                "max_request_duration_ms": round(self._duration_max_ms, 2),
                "endpoints": dict(self._by_endpoint),
                "rag_queries_total": self._rag_queries_total,
                "rag_errors_total": self._rag_errors_total,
                "avg_rag_duration_ms": rag_avg_ms,
            }

