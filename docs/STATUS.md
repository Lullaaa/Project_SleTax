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
(empty)
