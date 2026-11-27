import argparse
import json
import os
import re
import time
from dotenv import load_dotenv
from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI

from src.rag.vectorstore import get_hybrid_retriever

load_dotenv()

ETHIOPIC_RE = re.compile(r"[\u1200-\u137F]")


def is_amharic(text: str) -> bool:
    """Return True if the input contains Ge'ez / Amharic script characters."""
    return bool(ETHIOPIC_RE.search(text))


def get_llm():
    """Create the primary Gemini chat model with lightweight fallbacks."""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise ValueError("Missing GEMINI_API_KEY or GOOGLE_API_KEY in environment / .env")

    primary_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
    fallback_models = [
        m for m in ("gemini-2.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash")
        if m != primary_model
    ]

    primary = ChatGoogleGenerativeAI(
        model=primary_model,
        google_api_key=api_key,
        max_retries=1,
    )
    fallbacks = [
        ChatGoogleGenerativeAI(
            model=m,
            google_api_key=api_key,
            max_retries=1,
        )
        for m in fallback_models
    ]
    return primary.with_fallbacks(fallbacks)


def _invoke_with_backoff(runnable, payload, retries: int = 2):
    """Invoke a runnable with a short backoff if all models briefly return 503."""
    for attempt in range(retries + 1):
        try:
            result = runnable.invoke(payload)
            return result.strip() if isinstance(result, str) else result
        except Exception as exc:
            if "503" in str(exc) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise


def format_docs(docs: list[Document]) -> str:
    """Format retrieved documents with article headers for grounding."""
    blocks = []
    for doc in docs:
        meta = doc.metadata or {}
        art_num = meta.get("article_number", "?")
        title = meta.get("title", "")
        page = meta.get("page", "?")
        blocks.append(f"--- [Article {art_num}: {title} | Page {page}] ---\n{doc.page_content}")
    return "\n\n".join(blocks)


def rewrite_to_english(question: str, llm) -> str:
    """Translate an Amharic or mixed-language tax question into a clean English search query."""
    prompt = ChatPromptTemplate.from_messages([
        (
            "system",
            "Translate the Ethiopian income tax question into a concise, standalone English "
            "search query for Ethiopia's Federal Income Tax Proclamation No. 979/2016. "
            "Keep all numbers, Birr amounts, percentages, and article numbers exact. "
            "Return ONLY the English search query.",
        ),
        ("human", "{question}"),
    ])
    return _invoke_with_backoff(prompt | llm | StrOutputParser(), {"question": question})


def rerank_with_llm(query: str, docs: list[Document], llm, top_k: int = 5) -> list[Document]:
    """Optional lightweight LLM reranker over RRF candidate chunks."""
    if len(docs) <= 1:
        return docs[:top_k]

    candidates_text = "\n\n".join(
        f"ID: {d.metadata['chunk_id']} | Article {d.metadata['article_number']}: {d.metadata['title']}\n"
        f"{d.page_content[:500]}"
        for d in docs
    )
    prompt = ChatPromptTemplate.from_messages([
        (
            "system",
            "Rank the candidate legal excerpts by how directly they answer the query. "
            "Return ONLY a JSON array of the top chunk IDs in descending order of relevance, "
            'for example: ["art_19_chunk_0", "art_18_chunk_0"].',
        ),
        ("human", "Query: {query}\n\nCandidates:\n{candidates}"),
    ])
    raw = _invoke_with_backoff(
        prompt | llm | StrOutputParser(),
        {"query": query, "candidates": candidates_text},
    )
    try:
        cleaned = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        ranked_ids = json.loads(cleaned)
        doc_map = {d.metadata["chunk_id"]: d for d in docs}
        ordered = [doc_map[cid] for cid in ranked_ids if cid in doc_map]
        remaining = [d for d in docs if d.metadata["chunk_id"] not in set(ranked_ids)]
        return (ordered + remaining)[:top_k]
    except Exception:
        return docs[:top_k]


def generate_answer(
    original_question: str,
    english_query: str,
    context: str,
    llm,
    reply_in_amharic: bool = False,
    user_context: str = "",
) -> str:
    """Generate a grounded, cited answer directly in English or Amharic in a single call."""
    language_instruction = (
        "Write your final response in clear, natural Amharic, while keeping article citations "
        "in English format like [Article 19] or [Article 11(1)] and keeping all Birr amounts, "
        "percentages, and numbers exact."
        if reply_in_amharic
        else "Write your response in clear English, citing article numbers inline like [Article 19]."
    )

    prompt = ChatPromptTemplate.from_messages([
        (
            "system",
            "You are SleTax, a legal reference assistant for Ethiopia's Federal Income Tax "
            "Proclamation No. 979/2016.\n"
            "Rules:\n"
            "1. Answer ONLY using the retrieved proclamation excerpts provided below.\n"
            "2. {language_instruction}\n"
            "3. Quote tax rates, thresholds, brackets, and time limits accurately.\n"
            "4. If the retrieved excerpts do not answer the question or depend on Council of "
            "Ministers regulations / Ministry directives not shown, explicitly say so.\n"
            "5. Provide legal reference information only—not formal or binding tax advice.",
        ),
        (
            "human",
            "Optional user situation: {user_context}\n\n"
            "Retrieved Proclamation Excerpts:\n{context}\n\n"
            "User Question: {original_question}\n"
            "English Search Query: {english_query}",
        ),
    ])
    return _invoke_with_backoff(
        prompt | llm | StrOutputParser(),
        {
            "language_instruction": language_instruction,
            "user_context": user_context.strip() or "None provided",
            "context": context,
            "original_question": original_question,
            "english_query": english_query,
        },
    )


def ask_sletax(
    question: str,
    user_context: str = "",
    k: int = 5,
    use_reranker: bool = False,
) -> dict:
    """Run the end-to-end SleTax RAG pipeline for an English or Amharic question."""
    llm = get_llm()
    hybrid_retriever = get_hybrid_retriever()

    amharic_input = is_amharic(question)
    english_query = rewrite_to_english(question, llm) if amharic_input else question.strip()

    candidate_k = 10 if use_reranker else k
    docs = hybrid_retriever.search(english_query, k=candidate_k)
    if use_reranker:
        docs = rerank_with_llm(english_query, docs, llm, top_k=k)

    context = format_docs(docs)
    final_answer = generate_answer(
        original_question=question,
        english_query=english_query,
        context=context,
        llm=llm,
        reply_in_amharic=amharic_input,
        user_context=user_context,
    )

    sources = [
        {
            "chunk_id": d.metadata.get("chunk_id"),
            "article_number": d.metadata.get("article_number"),
            "title": d.metadata.get("title"),
            "page": d.metadata.get("page"),
            "snippet": d.page_content[:300] + ("..." if len(d.page_content) > 300 else ""),
        }
        for d in docs
    ]

    return {
        "answer": final_answer,
        "english_query": english_query,
        "is_amharic": amharic_input,
        "reranked": use_reranker,
        "sources": sources,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test SleTax RAG chain from terminal")
    parser.add_argument("question", type=str, help="Tax question in English or Amharic")
    parser.add_argument("--context", type=str, default="", help="Optional user situation")
    parser.add_argument("--rerank", action="store_true", help="Enable optional LLM reranking")
    args = parser.parse_args()

    result = ask_sletax(args.question, user_context=args.context, use_reranker=args.rerank)
    print(f"\n[Search Query]: {result['english_query']}")
    print(f"[Reranked]:     {result['reranked']}")
    print(f"\n[Answer]:\n{result['answer']}")
    print("\n[Sources]:")
    for s in result["sources"]:
        print(f"  - [{s['chunk_id']}] Article {s['article_number']}: {s['title']} (p. {s['page']})")