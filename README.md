# ResearchOS

**ResearchOS** is a production-ready, source-grounded Retrieval-Augmented Generation (RAG) web application for analyzing research papers. It ingests PDF, TXT, and Markdown documents into isolated per-session Pinecone namespaces, retrieves and reranks relevant passages, generates structured answers with citations, and includes persistent PostgreSQL storage, observability endpoints, and an integrated RAG evaluation dashboard.

---

## Architecture

```text
Client Browser
   │
   ▼
Nginx (:80, 20 MB upload limit, 120s upstream timeout)
   │
   ▼
Gunicorn + Flask App Factory (app.py, ProxyFix, CSRF, Security Headers)
   ├── Web Blueprint (src/web/routes.py)        ── /, /api-key, /upload, /ask
   ├── Evals Blueprint (src/web/evals.py)       ── /evals, /evals/run, /api/evals
   └── Health/Metrics (src/web/health.py)       ── /healthz, /readyz, /metrics
         │
         ├── Storage Layer (src/storage/)
         │     ├── PostgresSessionStore / InMemorySessionStore
         │     └── PostgresEvalStore / InMemoryEvalStore
         │
         └── RAG Pipeline (src/)
               ├── ingestion.py   (load → split → tag sections → embed → Pinecone)
               ├── retrieval.py   (vector search → rerank)
               └── summarizer.py  (context-grounded structured LLM output)
```

### Key Design Decisions
- **Stateless Multi-Worker Persistence**: When `DATABASE_URL` is configured, session state (`api_key`, document manifests, namespace metadata) and evaluation history are persisted in PostgreSQL (`psycopg3` + `psycopg_pool`) instead of process memory, allowing multi-worker Gunicorn execution. When `DATABASE_URL` is omitted, the app automatically falls back to in-memory stores for zero-dependency local testing.
- **Session & Vector Isolation**: Browser cookies store only a signed `session_id` and `csrf_token`. Uploaded documents are indexed into a SHA-256-derived Pinecone namespace per session and cleaned up after 12 hours of inactivity.
- **Observability**: Every request receives an `X-Request-ID` header, emits single-line JSON access logs (`src/monitoring.py`), and updates thread-safe request and RAG latency counters exposed at `/metrics`.

---

## Features

- **Document Ingestion & Q&A**: Upload up to 5 PDF/TXT/MD files (16 MB max per file) and ask questions with answer style (`auto`, `bullets`, `comparison`, `pros_cons`), section, and source filters.
- **RAG Evaluation Dashboard (`/evals`)**: Run retrieval recall and LLM-as-judge quality benchmarks (`correctness`, `groundedness`, `completeness`, `instruction_adherence`) via `POST /evals/run`, view per-case breakdowns, and track historical runs persisted in PostgreSQL or inspect them via `GET /api/evals`.
- **Health & Monitoring**:
  - `GET /healthz` — Liveness probe (`{"status": "ok"}`)
  - `GET /readyz` — Readiness probe verifying PostgreSQL connectivity (`503` if unreachable)
  - `GET /metrics` — JSON counters for requests, 5xx errors, endpoint traffic, request latency, and RAG query latency
- **Security Hardening**: CSRF token validation on all mutations, `HttpOnly`/`SameSite=Lax` cookies, strict `Content-Security-Policy`, `X-Frame-Options: DENY`, `no-store` caching, and non-root Docker execution.

---

## Project Structure

```text
├── app.py                        # Flask app factory, middleware, structured logging
├── Dockerfile                    # Non-root Python 3.11 + Gunicorn container image
├── compose.yaml                  # Local/base stack (app + PostgreSQL 16)
├── compose.prod.yaml             # Production override (+ Nginx reverse proxy on :80)
├── requirements.txt
├── .env.example
├── deploy/
│   ├── ec2-setup.sh              # Ubuntu EC2 Docker + Compose + UFW bootstrap
│   └── nginx.conf                # Reverse proxy config (20M body size, 120s timeout)
├── .github/workflows/
│   ├── ci.yml                    # Automated unittest + Docker build verification
│   └── deploy.yml                # SSH deployment to AWS EC2 on main
├── evals/
│   ├── dataset.json              # Benchmark questions & expected evidence
│   ├── data/                     # Bundled benchmark papers
│   └── run.py                    # Retrieval + LLM-as-judge evaluation runner
├── scripts/
│   └── ingest_cli.py             # Batch CLI ingestion utility
├── src/
│   ├── config.py                 # Centralized environment settings
│   ├── ingestion.py              # Document loading, chunking, Pinecone upsert/delete
│   ├── retrieval.py              # Semantic retrieval & reranking
│   ├── schemas.py                # Pydantic structured answer models
│   ├── summarizer.py             # Grounded answer generation
│   ├── monitoring.py             # JSON log formatter & MetricsRegistry
│   ├── storage/
│   │   ├── session_store.py      # SessionStore protocol & InMemorySessionStore
│   │   ├── postgres_store.py     # PostgresSessionStore (psycopg3 pool)
│   │   └── eval_store.py         # EvalStore, InMemoryEvalStore, PostgresEvalStore
│   └── web/
│       ├── routes.py             # Primary workspace routes
│       ├── evals.py              # Evaluation dashboard & JSON API routes
│       └── health.py             # /healthz, /readyz, /metrics
├── templates/                    # Jinja2 templates (index.html, evals.html)
├── static/                       # CSS assets
└── tests/                        # Unit test suite (unittest)
```

---

## Configuration

Copy `.env.example` to `.env` and configure the environment variables:

| Variable | Required | Description |
| :--- | :--- | :--- |
| `PINECONE_API_KEY` | Yes | Pinecone API key for vector storage |
| `PINECONE_INDEX_NAME` | No | Pinecone index name (default: `research-assistant`) |
| `FLASK_SECRET_KEY` | Yes (prod) | 64-char hex secret for signing session cookies |
| `COOKIE_SECURE` | Yes | Set `true` behind HTTPS, `false` for local/plain HTTP |
| `DATABASE_URL` | No | PostgreSQL URI; uses in-memory storage if omitted |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Compose | PostgreSQL credentials used by `compose.yaml` |
| `OPENAI_API_KEY` | No | Optional fallback for CLI ingestion and `/evals/run` |

Generate a secure `FLASK_SECRET_KEY`:
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

---

## Local Development

### Option 1: Python Virtual Environment (In-Memory)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Set PINECONE_API_KEY, FLASK_SECRET_KEY, and COOKIE_SECURE=false in .env
flask --app app run
```

### Option 2: Docker Compose (App + PostgreSQL 16)
```bash
cp .env.example .env
# Fill in PINECONE_API_KEY, FLASK_SECRET_KEY, POSTGRES_PASSWORD, and COOKIE_SECURE=false
docker compose up --build
```
The app will be available at `http://localhost:8000` (and `/evals`, `/readyz`, `/metrics`).

---

## Testing

Run the full unit test suite (no external API keys or running Postgres required):
```bash
python -m unittest discover -s tests -v
```
Tests cover web routes, CSRF protection, session isolation, `InMemorySessionStore` / `PostgresSessionStore` contracts, monitoring endpoints (`/readyz`, `/metrics`, `X-Request-ID`), evaluation scoring, and the evaluation dashboard (`/evals`, `/api/evals`).

---

## Deployment

### AWS EC2 (Docker Compose + Nginx)
1. Provision an Ubuntu 24.04 LTS instance with ports `22`, `80`, and `443` open (add a 2 GB swap file on `1 GB` RAM instances).
2. Clone the repository and run the bootstrap script:
   ```bash
   git clone https://github.com/HarshavardhanKakarla/ResearchOS.git
   cd ResearchOS
   chmod +x deploy/ec2-setup.sh
   ./deploy/ec2-setup.sh
   ```
3. Log out and back in, create `.env`, and start the production stack:
   ```bash
   docker compose -f compose.yaml -f compose.prod.yaml up -d --build
   ```
4. Verify with `curl http://localhost/readyz`.

### Render
Connect the GitHub repository as a **Docker** Web Service, set `Health Check Path` to `/healthz`, set `COOKIE_SECURE=true`, and provide `PINECONE_API_KEY`, `FLASK_SECRET_KEY`, and (optionally) `DATABASE_URL`.

### GitHub Actions CI/CD
- **CI (`.github/workflows/ci.yml`)**: Runs `unittest` and verifies the `Dockerfile` build on every push and pull request to `main`.
- **CD (`.github/workflows/deploy.yml`)**: Deploys to EC2 over SSH after `CI` passes when `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`, and `EC2_APP_DIR` are configured in repository secrets.

---

## License

See [LICENSE](LICENSE).
