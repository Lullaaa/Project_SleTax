# SleTax status log

Update this file at the end of each work session. The owner pastes the "Latest summary" into the planning chat.

## Where we are (December 2026)
- MVP deployed on Render (`main` branch, commit 26e36dd): hybrid retrieval, adaptive answer style, streaming, Amharic via translation.
- Repo recloned on Ubuntu. Environment setup in progress (`uv sync`, `.env`).
- Plan written: `docs/PLAN.md`. Order of work: ingestion and RAG accuracy first, full-stack product and deployment later.

## Decisions made
- Search in English. Translate Amharic questions in, answers out. Keep the Amharic law text stored (display and glossary), but do not search it yet. Compare strategies A (translate), B (direct multilingual), C (combined) by measurement.
- Admin document upload protected by a password. Drafts are reviewed, then published, with no downtime.
- Django + PostgreSQL (pgvector proposed) + React. Docker; Kubernetes only if needed.
- Monetization last. Core answers are not artificially limited.

## Next steps (Phase 0)
- [ ] Environment working locally; app runs; first question answered
- [ ] Download documents into `data/sources/` using the agreed folders and file names
- [ ] Inventory spreadsheet filled in (text or scan, language, status, amends)
- [ ] OCR bake-off on 3 or 4 sample files
- [ ] First 30 evaluation questions in `data/eval/` and an evaluation script skeleton
- [ ] Decide Chroma vs PostgreSQL+pgvector

## Open questions
- Official latest versions of the laws (asked mentor, no reply yet)
- Who reviews Amharic and tax content

## Latest summary (paste to the planning chat)
- Created branch `cleanup-hardening` after restoring `data/chroma_db` to clean state.
- Applied cleanup & hardening batch (only `src/api/main.py`, `src/rag/vectorstore.py`, `frontend/app.js`, `frontend/index.html`, `pyproject.toml`, `uv.lock`):
  - `src/api/main.py`: added FastAPI `lifespan` warm-up (`get_llm()`, `get_hybrid_retriever()`, `retriever.search("income tax", k=1)`) wrapped in `try/except`; replaced wildcard CORS with `ALLOWED_ORIGINS` env var (default `http://localhost:8000,https://project-sletax.onrender.com`) and `allow_credentials=False`; replaced raw exception messages with a generic client message while logging full tracebacks on the server (`/api/chat` and `/api/chat/stream`).
  - `src/rag/vectorstore.py`: capped article pinning to at most 2 explicitly named articles (best-scoring chunk each) so pinned articles cannot fill all `k` slots.
  - `frontend/index.html` & `frontend/app.js`: added pinned DOMPurify (`3.5.2` from cdnjs), sanitized all `marked.parse()` output before assigning to `innerHTML` (fails closed to escaped text if unavailable), removed hardcoded `k: 4` so the API default is used, and removed unused `typeMarkdownIntoBubble` / `stopTypingAnimation` / `typingTimer` code.
  - `pyproject.toml` & `uv.lock`: confirmed nothing imports `gradio` (only `GRADIO_SERVER_PORT` env var name in `src/ui/app.py`), removed `gradio>=6.32.0`, ran `uv lock` (removed 15 packages) and `uv sync --offline`.
- Verification (without calling Gemini):
  - `uv run --no-sync python -m compileall src` passed.
  - In-process FastAPI checks passed: warm-up failure caught cleanly, `/api/health` 200, CORS allow/deny + no credentials, generic error messages on `/api/chat` and `/api/chat/stream`, static routes 200, and pinning cap unit test (3 mentioned articles + multi-chunk Article 2 -> 1 chunk each of first 2 articles pinned).
  - Real `uvicorn src.api.main:app` started cleanly in the offline sandbox (warm-up caught DNS failure cleanly), `GET /api/health` returned `200 {"status":"ok"}`. Restored `data/chroma_db/chroma.sqlite3` after Chroma touched it on open.
- Skipped / not run: `node --check frontend/app.js` (`node` not installed); live Gemini call (per constraint); SRI hash on DOMPurify CDN tag (avoided guessing a hash). Did not touch `tools.py`, `src/ui/app.py`, `src/ingestion/`, `src/project_sletax/`, or `.env`. No commits pushed.
