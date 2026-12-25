import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path
from dotenv import load_dotenv
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from rank_bm25 import BM25Okapi


load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
JSON_PATH = ROOT_DIR / "data" / "processed" / "ITP_979_2016.json"
CHROMA_DIR = ROOT_DIR / "data" / "chroma_db"
COLLECTION_NAME = "itp_979_2016_en"

CLAUSE_SPLIT_RE = re.compile(r"\n(?=(?:\d+/|\(\d+\)|[a-z]\)))")
TOKEN_RE = re.compile(r"[a-z0-9]+(?:[./%-][a-z0-9]+)*")
ARTICLE_REF_RE = re.compile(r"\b(?:article|art\.?)\s*(\d+)\b", re.IGNORECASE)


def _tokenize(text: str) -> list[str]:
    """Tokenize text while preserving numbers, percentages, and hyphenated legal terms."""
    return TOKEN_RE.findall(text.lower())


def _format_tables(tables: list) -> str:
    """Convert article table rows into readable text lines for indexing."""
    if not tables:
        return ""
    blocks = []
    for t_idx, table in enumerate(tables, start=1):
        row_lines = []
        for row in table:
            cells = [str(c).strip() for c in row if str(c).strip()]
            if cells:
                row_lines.append(" | ".join(cells))
        if row_lines:
            blocks.append(f"[Table {t_idx}]\n" + "\n".join(row_lines))
    return "\n\n".join(blocks)


def _split_long_article(body: str, max_chars: int = 1400) -> list[str]:
    """Keep short/medium articles whole; split long articles along legal clause boundaries."""
    if len(body) <= max_chars:
        return [body] if body else []

    clauses = [c.strip() for c in CLAUSE_SPLIT_RE.split(body) if c.strip()]
    chunks: list[str] = []
    current = ""

    for clause in clauses:
        if current and len(current) + len(clause) + 1 > max_chars:
            chunks.append(current.strip())
            current = clause
        else:
            current = f"{current}\n{clause}".strip() if current else clause

    if current:
        chunks.append(current.strip())

    return chunks or [body]


def load_article_documents(json_path: Path = JSON_PATH) -> list[Document]:
    """Load articles from ITP_979_2016.json into clause-aware LangChain Documents."""
    if not json_path.exists():
        raise FileNotFoundError(f"Processed JSON not found at: {json_path}")

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    documents: list[Document] = []
    for art in data.get("articles", []):
        art_num = art.get("article_number")
        title = (art.get("title") or "").strip()
        part = (art.get("part") or "").strip()
        page = art.get("page")
        body = (art.get("text") or "").strip()
        tables_text = _format_tables(art.get("tables") or [])

        header = f"Article {art_num}: {title}"
        if part:
            header += f"\nSection: {part}"

        body_chunks = _split_long_article(body)
        if not body_chunks and tables_text:
            body_chunks = [""]

        for idx, chunk_text in enumerate(body_chunks):
            parts = [header]
            if chunk_text:
                parts.append(chunk_text)
            # Attach tables to the last chunk of the article so rate schedules stay grounded
            if tables_text and idx == len(body_chunks) - 1:
                parts.append(tables_text)

            page_content = "\n\n".join(parts).strip()
            if not page_content:
                continue

            chunk_id = f"art_{art_num}_chunk_{idx}"
            documents.append(
                Document(
                    page_content=page_content,
                    metadata={
                        "chunk_id": chunk_id,
                        "article_number": art_num,
                        "title": title,
                        "part": part,
                        "page": page,
                        "proclamation_no": data.get("proclamation_no", "979/2016"),
                    },
                )
            )

    return documents


def get_embeddings() -> GoogleGenerativeAIEmbeddings:
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise ValueError("Missing GEMINI_API_KEY or GOOGLE_API_KEY in environment / .env")

    return GoogleGenerativeAIEmbeddings(
        model="models/gemini-embedding-001",
        google_api_key=api_key,
    )


class HybridLegalRetriever:
    """Combines BM25 keyword search and Chroma vector search via Reciprocal Rank Fusion (RRF)."""

    def __init__(self, vectorstore: Chroma, documents: list[Document], rrf_k: int = 30):
        self.vectorstore = vectorstore
        self.documents = documents
        self.doc_by_id = {d.metadata["chunk_id"]: d for d in documents}
        self.rrf_k = rrf_k
        tokenized_corpus = [_tokenize(d.page_content) for d in documents]
        self.bm25 = BM25Okapi(tokenized_corpus)
        self._query_vec_cache: dict[str, list[float]] = {}

    def _bm25_search(self, query: str, top_n: int = 15) -> list[Document]:
        tokens = _tokenize(query)
        if not tokens:
            return []
        scores = self.bm25.get_scores(tokens)
        ranked_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        return [self.documents[i] for i in ranked_indices[:top_n] if scores[i] > 0]

    def _vector_search(self, query: str, top_n: int) -> list[Document]:
        """Semantic search. The query embedding (one network call) is cached for repeated questions."""
        key = query.strip().lower()
        try:
            vec = self._query_vec_cache.get(key)
            if vec is None:
                vec = self.vectorstore.embeddings.embed_query(query)
                if len(self._query_vec_cache) > 512:
                    self._query_vec_cache.clear()
                self._query_vec_cache[key] = vec
            return self.vectorstore.similarity_search_by_vector(vec, k=top_n)
        except Exception:
            # Fall back to the standard path if the cached-vector route is unavailable
            return self.vectorstore.similarity_search(query, k=top_n)

    def search(self, query: str, k: int = 5, candidate_pool: int = 15) -> list[Document]:
        bm25_docs = self._bm25_search(query, top_n=candidate_pool)
        vector_docs = self._vector_search(query, candidate_pool)

        rrf_scores: dict[str, float] = {}

        for rank, doc in enumerate(bm25_docs, start=1):
            cid = doc.metadata["chunk_id"]
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (1.0 / (self.rrf_k + rank))

        for rank, doc in enumerate(vector_docs, start=1):
            cid = doc.metadata.get("chunk_id")
            if cid:
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + (1.0 / (self.rrf_k + rank))

        # Pin at most 2 explicitly named articles (best-scoring chunk each) so
        # pinned articles cannot fill all k slots.
        pinned_ids: list[str] = []
        mentioned_articles = list(dict.fromkeys(int(m) for m in ARTICLE_REF_RE.findall(query)))[:2]
        for art_num in mentioned_articles:
            art_cids = [
                doc.metadata["chunk_id"]
                for doc in self.documents
                if doc.metadata.get("article_number") == art_num
            ]
            if art_cids:
                best_cid = max(art_cids, key=lambda cid: rrf_scores.get(cid, -1.0))
                pinned_ids.append(best_cid)

        sorted_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)
        merged_ids = list(dict.fromkeys(pinned_ids + sorted_ids))

        return [self.doc_by_id[cid] for cid in merged_ids[:k] if cid in self.doc_by_id]


_CACHED_HYBRID: HybridLegalRetriever | None = None


def build_vectorstore(
    json_path: Path = JSON_PATH,
    persist_dir: Path = CHROMA_DIR,
    rebuild: bool = False,
) -> tuple[Chroma, list[Document]]:
    """Build or load the persisted Chroma vector store alongside chunked Documents."""
    embeddings = get_embeddings()
    docs = load_article_documents(json_path)

    if rebuild and persist_dir.exists():
        shutil.rmtree(persist_dir)

    persist_dir.mkdir(parents=True, exist_ok=True)

    if not rebuild and any(persist_dir.iterdir()):
        store = Chroma(
            collection_name=COLLECTION_NAME,
            embedding_function=embeddings,
            persist_directory=str(persist_dir),
        )
        return store, docs

    # Embed in small batches with pauses: the Gemini free tier allows only ~100 embedding
    # requests per minute, and the document has more chunks than that.
    store = Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=str(persist_dir),
    )
    batch_size = 40
    for start in range(0, len(docs), batch_size):
        batch = docs[start:start + batch_size]
        for attempt in range(6):
            try:
                store.add_documents(batch, ids=[d.metadata["chunk_id"] for d in batch])
                break
            except Exception as exc:
                text = str(exc)
                if ("429" in text or "RESOURCE_EXHAUSTED" in text) and attempt < 5:
                    print("Rate limit reached, waiting 60 seconds before retrying...")
                    time.sleep(60)
                    continue
                raise
        print(f"Embedded {min(start + batch_size, len(docs))}/{len(docs)} chunks")
        if start + batch_size < len(docs):
            time.sleep(30)  # stay under the per-minute limit
    print(f"Indexed {len(docs)} chunks across 102 articles into '{persist_dir}'.")
    return store, docs


def get_hybrid_retriever(rebuild: bool = False) -> HybridLegalRetriever:
    """Return a cached HybridLegalRetriever (BM25 + Chroma + RRF)."""
    global _CACHED_HYBRID
    if _CACHED_HYBRID is None or rebuild:
        store, docs = build_vectorstore(rebuild=rebuild)
        _CACHED_HYBRID = HybridLegalRetriever(vectorstore=store, documents=docs)
    return _CACHED_HYBRID


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build and test Hybrid BM25 + Chroma RRF Retriever")
    parser.add_argument("--rebuild", action="store_true", help="Rebuild Chroma index with chunk IDs")
    parser.add_argument("--test-query", type=str, default="Article 19 30% corporate rate", help="Sample query")
    args = parser.parse_args()

    hybrid = get_hybrid_retriever(rebuild=args.rebuild)
    results = hybrid.search(args.test_query, k=5)
    print(f"\nTop {len(results)} Hybrid RRF results for: {args.test_query!r}")
    for i, doc in enumerate(results, start=1):
        meta = doc.metadata
        print(f"{i}. [{meta['chunk_id']}] Article {meta['article_number']} — {meta['title']} (p. {meta['page']})")