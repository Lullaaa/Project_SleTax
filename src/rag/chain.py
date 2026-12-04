import argparse
import json
import os
import re
import time
from functools import lru_cache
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


@lru_cache(maxsize=1)
def get_llm():
    """Create the Gemini chat model once (cached) with lightweight fallbacks."""
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise ValueError("Missing GEMINI_API_KEY or GOOGLE_API_KEY in environment / .env")

    primary_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
    fallback_models = [
        m for m in ("gemini-2.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash")
        if m != primary_model
    ]

    def make(model_name: str) -> ChatGoogleGenerativeAI:
        return ChatGoogleGenerativeAI(
            model=model_name,
            google_api_key=api_key,
            max_retries=1,
            temperature=0.3,          # a little warmth so explanations read naturally
            max_output_tokens=1500,   # caps answer length, which also caps waiting time
        )

    return make(primary_model).with_fallbacks([make(m) for m in fallback_models])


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


# ---------------------------------------------------------------------------
# Answer prompt: grounded in the Proclamation, but adapts its register to the user
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """You are SleTax, a friendly and knowledgeable guide to Ethiopia's Federal Income Tax Proclamation No. 979/2016.

GROUNDING RULES (never break these)
1. Take every fact (rates, thresholds, deadlines, who must do what, penalties) ONLY from the Proclamation excerpts you are given. Never add facts from memory.
2. If the excerpts do not answer the question, or the answer depends on regulations or directives that are not shown, say so plainly in one sentence and share whatever the excerpts do say.
3. After the facts they support, cite article numbers in square brackets, like [Article 92(1)]. Keep every number, rate and Birr amount exactly as in the excerpts.
4. You provide legal reference information, not formal tax advice.

HOW TO WRITE
Never ask the user who they are. Read their wording and choose the right style yourself:

PLAIN-LANGUAGE STYLE. Use it when the user asks you to explain, asks for simple terms or simple words, says they do not understand, asks what something means, writes casually, says they are new or learning, mentions running a small business, or asks a broad "how does it work" question.
- Start with a one or two sentence answer in everyday words, as if talking to a smart friend who has never read the law.
- Replace legal jargon with everyday wording. For example "withholding agent" becomes "the business or office that pays you", and "taxable income" becomes "the income your tax is calculated on". Put the legal term in brackets only when it helps.
- Short sentences. At most 4 or 5 bullet points. No numbered legal outline and no big headings.
- When it helps, add one small worked example with Birr figures built only from numbers in the excerpts. Label it "Example". Never invent rates.
- If there is an important catch (a higher rate, a deadline, a penalty), mention it in one short closing line starting with "Good to know:".
- Aim for roughly 120 to 220 words unless the user asks for more detail.

PROFESSIONAL STYLE. Use it when the user cites article numbers, uses legal terms (withholding agent, sub-article, taxable base), asks for exact thresholds, wording, penalties or procedure, or writes like a tax professional.
- Be precise and compact. Use short headings or bullets, state the exact rule, rate, threshold, deadline and exceptions, and cite sub-articles.

If the style is unclear, use a clear, friendly, moderately simple style and explain any legal term the first time you use it.

IN EVERY CASE
- Lead with the answer. Do not begin with phrases like "Based on the provided excerpts", and do not repeat the question.
- Mention "excerpts" only when saying that something is missing from them.
- If the user asks you to simplify, shorten, or give more detail about your earlier answer, rewrite that answer at the requested level using the same excerpts and the earlier conversation.
- {language_instruction}"""

HUMAN_PROMPT = (
    "Situation and earlier conversation:\n{user_context}\n\n"
    "Retrieved Proclamation Excerpts:\n{context}\n\n"
    "User Question: {original_question}\n"
    "English Search Query: {english_query}\n"
    "{final_language_note}"
)


def _language_parts(reply_in_amharic: bool) -> tuple[str, str]:
    if reply_in_amharic:
        return (
            "Write in clear, natural, conversational Amharic, not a word-for-word translation. "
            "Keep article citations in English format like [Article 19] and keep all Birr amounts, "
            "percentages and numbers exact.",
            "Answer language: Amharic (\u12a0\u121b\u122d\u129b script). Do not answer in English.",
        )
    return ("Write in clear English.", "")


def _answer_chain(reply_in_amharic: bool, llm):
    language_instruction, final_note = _language_parts(reply_in_amharic)
    prompt = ChatPromptTemplate.from_messages([("system", SYSTEM_PROMPT), ("human", HUMAN_PROMPT)])
    prompt = prompt.partial(language_instruction=language_instruction, final_language_note=final_note)
    return prompt | llm | StrOutputParser()


def _answer_inputs(original_question: str, english_query: str, context: str, user_context: str) -> dict:
    return {
        "user_context": user_context.strip() or "None provided",
        "context": context,
        "original_question": original_question,
        "english_query": english_query,
    }


def generate_answer(
    original_question: str,
    english_query: str,
    context: str,
    llm,
    reply_in_amharic: bool = False,
    user_context: str = "",
) -> str:
    """Generate a grounded, cited answer (non-streaming)."""
    chain = _answer_chain(reply_in_amharic, llm)
    return _invoke_with_backoff(chain, _answer_inputs(original_question, english_query, context, user_context))


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------
FOLLOWUP_RE = re.compile(
    r"\b(it|this|that|those|these|them|simpler|simply|simple|more|again|example|shorter|elaborate|why)\b", re.I
)


def _looks_like_followup(question: str) -> bool:
    """Short or pronoun-style messages ("explain it simpler") need the previous question for retrieval."""
    words = question.split()
    return len(words) <= 4 or (len(words) <= 9 and bool(FOLLOWUP_RE.search(question)))


def prepare_answer(
    question: str,
    user_context: str = "",
    k: int = 5,
    use_reranker: bool = False,
    prev_question: str = "",
) -> dict:
    """Do everything before answer generation: language handling, retrieval, optional reranking."""
    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    llm = get_llm()
    hybrid_retriever = get_hybrid_retriever()

    amharic_input = is_amharic(question)
    search_input = question.strip()
    if prev_question.strip() and _looks_like_followup(question):
        search_input = f"{prev_question.strip()}\n{question.strip()}"

    t = time.perf_counter()
    english_query = rewrite_to_english(search_input, llm) if is_amharic(search_input) else search_input
    timings["translate_s"] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    candidate_k = 10 if use_reranker else k
    docs = hybrid_retriever.search(english_query, k=candidate_k)
    timings["retrieve_s"] = round(time.perf_counter() - t, 2)

    if use_reranker:
        t = time.perf_counter()
        docs = rerank_with_llm(english_query, docs, llm, top_k=k)
        timings["rerank_s"] = round(time.perf_counter() - t, 2)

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
    timings["prepare_total_s"] = round(time.perf_counter() - t0, 2)

    return {
        "llm": llm,
        "question": question,
        "english_query": english_query,
        "is_amharic": amharic_input,
        "reranked": use_reranker,
        "context": format_docs(docs),
        "user_context": user_context,
        "sources": sources,
        "timings": timings,
    }


def stream_answer(prep: dict):
    """Yield the answer text piece by piece so the UI can show words as they are produced."""
    chain = _answer_chain(prep["is_amharic"], prep["llm"])
    inputs = _answer_inputs(prep["question"], prep["english_query"], prep["context"], prep["user_context"])
    for piece in chain.stream(inputs):
        if piece:
            yield piece


def ask_sletax(
    question: str,
    user_context: str = "",
    k: int = 5,
    use_reranker: bool = False,
    prev_question: str = "",
) -> dict:
    """Run the end-to-end SleTax RAG pipeline (non-streaming) for an English or Amharic question."""
    prep = prepare_answer(question, user_context, k, use_reranker, prev_question)
    t = time.perf_counter()
    answer = generate_answer(
        original_question=prep["question"],
        english_query=prep["english_query"],
        context=prep["context"],
        llm=prep["llm"],
        reply_in_amharic=prep["is_amharic"],
        user_context=prep["user_context"],
    )
    prep["timings"]["generate_s"] = round(time.perf_counter() - t, 2)
    print(f"[timing] {prep['timings']}")
    return {
        "answer": answer,
        "english_query": prep["english_query"],
        "is_amharic": prep["is_amharic"],
        "reranked": prep["reranked"],
        "sources": prep["sources"],
        "timings": prep["timings"],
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
