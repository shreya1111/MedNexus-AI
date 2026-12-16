# Prototypes

Experimental code that is **not part of the product and must not be deployed**.

## `ai-services/`

An early FastAPI prototype. It is kept for reference only, because it is unsafe
to run as a service:

- No authentication, and CORS is open to every origin.
- The "drug interaction" agent returns `safe_to_proceed: true` without checking
  anything, and the "diagnosis" and "research" agents return placeholder text.
- The "ML" predictions are hand-written threshold rules, not the trained models
  in `ml-models/`.
- `/api/rag/upload` claims to embed documents into Pinecone but does nothing.

The real implementation of chat, search and report analysis is in
`backend/app/` and `scripts/ai/`. If any prototype feature is revived, port it
there so it gets authentication, authorization, rate limiting and tests.
