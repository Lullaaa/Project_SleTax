from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.rag.chain import ask_sletax

app = FastAPI(title="SleTax API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


class HistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1)


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Tax question in English or Amharic")
    user_context: str = Field(default="", description="Optional situation or taxpayer context")
    history: list[HistoryTurn] = Field(default_factory=list, description="Previous turns in this chat")
    k: int = Field(default=5, ge=1, le=10)
    use_reranker: bool = Field(default=False)


class SourceItem(BaseModel):
    chunk_id: str | None = None
    article_number: int | str | None = None
    title: str | None = None
    page: int | str | None = None
    snippet: str = ""


class ChatResponse(BaseModel):
    answer: str
    english_query: str
    is_amharic: bool
    reranked: bool
    sources: list[SourceItem]


def _build_context_with_history(user_context: str, history: list[HistoryTurn]) -> str:
    sections: list[str] = []

    if user_context.strip():
        sections.append(f"Taxpayer situation: {user_context.strip()}")

    if history:
        recent_turns = history[-4:]
        formatted = "\n".join(
            f"{'User' if t.role == 'user' else 'Assistant'}: {t.content.strip()}"
            for t in recent_turns
            if t.content.strip()
        )
        if formatted:
            sections.append(f"Earlier messages in this chat:\n{formatted}")

    return "\n\n".join(sections)


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/chat", response_model=ChatResponse)
def chat_endpoint(payload: ChatRequest) -> ChatResponse:
    try:
        effective_context = _build_context_with_history(payload.user_context, payload.history)
        result = ask_sletax(
            question=payload.question,
            user_context=effective_context,
            k=payload.k,
            use_reranker=payload.use_reranker,
        )
        return ChatResponse(**result)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/")
def serve_index():
    index_file = FRONTEND_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"message": "SleTax API running. Add frontend/index.html to view the UI."}