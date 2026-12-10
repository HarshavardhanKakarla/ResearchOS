import os
import re
import unittest
from unittest.mock import patch

os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key")
os.environ.setdefault("FLASK_SECRET_KEY", "test-flask-secret-key")
os.environ["COOKIE_SECURE"] = "false"

from app import create_app
from src.storage import InMemoryEvalStore, InMemorySessionStore


class EvalDashboardTests(unittest.TestCase):
    def setUp(self):
        self.eval_store = InMemoryEvalStore()
        self.app = create_app(
            session_store=InMemorySessionStore(),
            eval_store=self.eval_store,
        )
        self.client = self.app.test_client()

    def _csrf_token(self) -> str:
        resp = self.client.get("/evals")
        match = re.search(rb'name="csrf_token" value="([^"]+)"', resp.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def test_evals_dashboard_empty_state(self):
        resp = self.client.get("/evals")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Evaluation Dashboard", resp.data)
        self.assertIn(b"No evaluation runs recorded yet", resp.data)

    @patch("src.web.evals.run_evaluation")
    def test_trigger_eval_persists_and_renders_report(self, mock_run_eval):
        mock_run_eval.return_value = {
            "model": "gpt-4o-mini",
            "retrieval_k": 4,
            "metrics": {"mean_quality": 4.5, "evidence_recall": 0.9},
            "passed": True,
            "cases": [
                {
                    "name": "alpha_summary",
                    "retrieval_evidence": {"recall": 1.0},
                    "judge": {
                        "correctness": 5,
                        "groundedness": 4,
                        "completeness": 5,
                        "instruction_adherence": 4,
                        "feedback": "Accurate and well grounded.",
                    },
                }
            ],
        }

        token = self._csrf_token()
        self.client.post(
            "/api-key",
            data={"csrf_token": token, "api_key": "sk-test-eval-key"},
        )

        resp = self.client.post(
            "/evals/run",
            data={"csrf_token": token},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"alpha_summary", resp.data)
        self.assertIn(b"4.50", resp.data)
        self.assertIn(b"90%", resp.data)

        api_resp = self.client.get("/api/evals")
        self.assertEqual(api_resp.status_code, 200)
        runs = api_resp.json["runs"]
        self.assertEqual(len(runs), 1)
        self.assertTrue(runs[0]["passed"])
        self.assertEqual(runs[0]["mean_quality"], 4.5)

