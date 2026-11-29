# Tech stack and rules

## Stack
- Backend: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic migrations.
- Database: PostgreSQL 16 with pgvector; Postgres full-text search for keyword retrieval.
- Frontend: Next.js with React and TypeScript (strict mode), Tailwind CSS.
- Extension: Chrome Manifest V3, TypeScript.
- Models: LLM and embedding provider behind a single interface in backend/app/llm/ so providers can be swapped; cross-encoder reranker; NLI model for citation checks.
- Testing: pytest (backend), Vitest (frontend). CI on GitHub Actions.
- Local dev: Docker Compose.

## Rules
- Every module ships with tests. Unit tests make no network calls; use recorded fixtures or fakes.
- All secrets come from environment variables (see .env.example). Never hard-code keys or commit .env.
- Every external API call has a timeout, retries with backoff, and rate limiting.
- LLM prompts live in backend/app/prompts/ as versioned files, not inline strings.
- Ingestion and data scripts are idempotent: re-running skips existing records.
- IDs for chunks and claims are deterministic (hash of source + position) so benchmark labels stay stable.
- Log one trace per request with a span per pipeline step (extraction, cache, retrieval, rerank, verdict, checks).
- Type hints everywhere; ruff for linting and formatting.
- Keep functions small and pure where possible; I/O at the edges.
