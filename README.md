# MedNexus AI

A medical information assistant: chat with a retrieval-augmented (RAG) assistant, search a
medical knowledge base, upload and analyse medical reports, and manage users.

> **Not a medical device.** MedNexus provides general health information and AI-generated
> summaries. It does not diagnose, prescribe, or replace a clinician. AI output can be wrong.

## Architecture

```
frontend/    React 18 + Vite + TypeScript SPA (Tailwind, Radix UI, React Query, Zustand)
backend/     FastAPI + SQLAlchemy (async) + Alembic: auth, chat, search, reports, documents, admin
scripts/     RAG pipeline: ingestion, chunking, embeddings, ChromaDB retrieval, medical assistant
config/      YAML configuration for the RAG pipeline (retrieval, embeddings, assistant)
datasets/    Source documents and processed chunks (generated, git-ignored)
storage/     ChromaDB index and chat sessions (generated, git-ignored)
docs/        Design documents, phase notes, deployment guide
prototypes/  Experimental code that is NOT deployed (see prototypes/README.md)
```

Request flow: browser → nginx (static files, `/api` proxy) → FastAPI → PostgreSQL, plus
ChromaDB (local) for retrieval and the SambaNova API for LLM answers.

Embeddings are computed locally with sentence-transformers (see `config/embedding.yaml`).
Only the chat/analysis LLM calls leave the server.

## Quick start (development)

Requirements: Python 3.11, Node 20.

```bash
# Backend
cd backend
python -m venv .venv && source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -r ../requirements-kb.txt                      # optional: chat, search, report analysis
cp .env.example .env                                       # then set SECRET_KEY (see the file)
python -m app.cli create-superuser --email you@example.com # first admin account
uvicorn app.main:app --reload                              # http://localhost:8000/docs

# Frontend (second terminal)
cd frontend
npm ci
npm run dev                                                # http://localhost:3000 (proxies /api)
```

Without `requirements-kb.txt` the API still starts; the AI endpoints answer `503`.
Without `SAMBANOVA_API_KEY` chat and report analysis answer `503`.
Without `SMTP_HOST` no email is sent; in development the message, including its link,
is written to the log.

## Tests and checks

```bash
cd backend  && pytest                       # API tests (104)
pytest scripts/tests                        # RAG pipeline tests (from the repo root)
cd frontend && npm run lint && npm test && npm run build
```

CI (`.github/workflows/ci-cd.yml`) runs all of the above, migrations, `pip-audit`,
`npm audit` and a secret scan.

## Configuration

All backend settings are environment variables; `backend/.env.example` documents each one.
Production refuses to start unless:

- `SECRET_KEY` is a random value of at least 32 characters
- `DEBUG` is off, `ALLOWED_ORIGINS` and `ALLOWED_HOSTS` are explicit
- `DATABASE_URL` points to PostgreSQL

Schema changes are managed with Alembic (`alembic upgrade head`). Set
`AUTO_CREATE_TABLES=false` in production.

## Deployment

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for the production checklist, a container-free
setup (systemd + nginx), backups and operations notes.

## Security model

- Passwords: bcrypt, minimum 8 characters with a letter and a digit.
- Sessions: 30-minute access tokens and 7-day single-use refresh tokens. Reusing a rotated
  refresh token revokes every session of that user. Password change/reset and account
  deactivation also revoke sessions.
- Authorization: every document, report and chat session is scoped to its owner. Admin
  endpoints require `is_superuser`, which can only be granted from the CLI.
- Self-registration always creates a `patient`; roles are changed by an administrator.
- Uploads (PDF, TXT, MD up to 10 MB) are validated by extension **and** file signature,
  stored under random names, and served back as attachments.
- Rate limits on login, registration, refresh, password reset and every AI endpoint.
- Tokens are stored in the browser's `localStorage`. The nginx configuration sets a strict
  Content-Security-Policy to limit XSS; moving the refresh token to an HttpOnly cookie is the
  next hardening step.

## Known limitations

- The AI answers come from an LLM and a small curated knowledge base; they are not verified
  medical advice.
- The knowledge base index (`storage/chroma_db`) is built with the CLI (`python scripts/cli/main.py`)
  and is not shipped in the repository.
- One API worker per container: the embedding model and vector index are loaded per process.

## License

MIT, see [LICENSE](LICENSE).
