import os
import unittest

os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key")
os.environ.setdefault("FLASK_SECRET_KEY", "test-flask-secret-key")
os.environ["COOKIE_SECURE"] = "false"

from app import create_app
from src.storage import InMemorySessionStore


class _FailingPingStore(InMemorySessionStore):
    def ping(self) -> bool:
        return False


class _HealthyPingStore(InMemorySessionStore):
    def ping(self) -> bool:
        return True


class MonitoringTests(unittest.TestCase):
    def test_readyz_reports_in_memory_without_ping(self):
        client = create_app(session_store=InMemorySessionStore()).test_client()
        response = client.get("/readyz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ready", "database": "in_memory"})

    def test_readyz_returns_503_when_db_ping_fails(self):
        client = create_app(session_store=_FailingPingStore()).test_client()
        response = client.get("/readyz")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {"status": "unavailable", "database": "error"})

    def test_readyz_returns_200_when_db_ping_succeeds(self):
        client = create_app(session_store=_HealthyPingStore()).test_client()
        response = client.get("/readyz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ready", "database": "ok"})

    def test_metrics_and_request_id_header(self):
        client = create_app(session_store=InMemorySessionStore()).test_client()
        health_resp = client.get("/healthz", headers={"X-Request-ID": "req-abc-123"})
        self.assertEqual(health_resp.headers["X-Request-ID"], "req-abc-123")

        metrics_resp = client.get("/metrics")
        self.assertEqual(metrics_resp.status_code, 200)
        data = metrics_resp.json
        self.assertGreaterEqual(data["requests_total"], 1)
        self.assertIn("health.health", data["endpoints"])
        self.assertIn("avg_request_duration_ms", data)
        self.assertIn("rag_queries_total", data)

