# SleTax: project rules for coding agents

## What this project is
SleTax is a RAG assistant that answers questions about Ethiopian tax law, in English and Amharic, with cited articles. Today (MVP) it knows one document: Federal Income Tax Proclamation No. 979/2016. The next goal is many documents, higher accuracy, then a Django + React product.
Planning and design decisions are made by the owner (Leul) in a separate Claude chat. The full plan is in `docs/PLAN.md` (text copy of `docs/SleTax_End_to_End_Plan.pdf`). Current progress is in `docs/STATUS.md`. Read them only when relevant to the task.

## Code map
- `src/ingestion/ingest_ITP.py`: parses the PDF into `data/processed/ITP_979_2016.json` (102 articles)
- `src/rag/vectorstore.py`: clause-aware chunking, Gemini embeddings, Chroma, BM25, hybrid retrieval (RRF)
- `src/rag/chain.py`: language detection, Amharic to English query, optional rerank, answer prompt, streaming
- `src/rag/tools.py`: tax calculators (employment, business, rental, other income). NOT yet wired into `src/api/main.py`; only used by `src/ui/app.py`
- `src/api/main.py`: FastAPI API (`/api/chat`, `/api/chat/stream`, `/api/health`), serves `frontend/`
- `frontend/`: plain HTML/CSS/JS chat UI (streaming, sources panel)
- `data/`: `corpus/` (source PDF), `processed/` (JSON), `chroma_db/` (vector index, committed)

## Commands (Python 3.13, managed with uv)
- Install: `uv sync`
- Run: `uv run uvicorn src.api.main:app --reload --port 8000`
- Rebuild index: `uv run python -m src.rag.vectorstore --rebuild` (batched, slow because of Gemini free-tier limits)
- CLI test: `uv run python -m src.rag.chain "your question"`
- Needs `GEMINI_API_KEY` in `.env`

## Hard rules
- Never read, print, edit or commit `.env` or any secret. Never push to `main` without the owner's approval; work on a feature branch.
- Never edit original source documents in `data/sources/` (or `data/corpus/`). Processed data can be regenerated.
- Keep the RAG code independent of any web framework (it will be reused by Django, Telegram and tests).
- Answers must stay grounded in retrieved text. Never add legal facts from memory. Never invent rates, article numbers or deadlines.
- Any change to retrieval, prompts, chunking or translation must be checked against the evaluation set once it exists (`data/eval/`). Report before/after numbers.
- Keep Amharic numbers, percentages and `[Article N]` citations unchanged through translation.
- Prefer small, reviewable diffs. Explain a plan before large changes. Do not refactor unrelated code.

## Known issues
- Calculators use the 2016 brackets. Proclamation No. 1395/2025 changed income tax brackets and rates. Data-driven, dated rate tables are planned.
- Only one law is ingested. More documents (some scanned, some bilingual) are planned.
- Gemini free tier: ~100 embedding requests/minute (429 errors).
- Docker build failed on the owner's machine because of container DNS. Parked.

## Working agreement
- Update `docs/STATUS.md` at the end of each work session: what changed, what was run, results, open questions.
- If a task needs official documents or a legal decision, ask the owner. Do not guess.
