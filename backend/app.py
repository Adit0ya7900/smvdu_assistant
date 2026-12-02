"""FastAPI server exposing the SMVDU RAG chatbot, crawler control, and frontend."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import DEFAULT_CHAT_MODEL, DEFAULT_TOP_K, FRONTEND_DIST_DIR, TARGET_BASE_URL
from backend.crawler import SMVDUCrawler, load_crawled_documents
from backend.rag import SMVDURagPipeline, list_ollama_models
from backend.vectorstore import SMVDUVectorStore

app = FastAPI(
    title="SMVDU Campus RAG API",
    description="Web crawler + ChromaDB + Ollama RAG assistant for https://smvdu.ac.in/",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

vector_store = SMVDUVectorStore()
rag_pipeline = SMVDURagPipeline(vector_store)

_crawl_lock = threading.Lock()
_crawl_state: dict = {
    "running": False,
    "phase": "idle",
    "message": "Ready to crawl https://smvdu.ac.in/",
    "pages_crawled": 0,
    "pdfs_parsed": 0,
    "failed_count": 0,
    "total_discovered": 0,
    "chunks_indexed": 0,
    "total_chunks": 0,
    "current_url": "",
    "started_at": None,
    "finished_at": None,
    "error": None,
}


class ChatTurn(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: list[ChatTurn] = Field(default_factory=list)
    model: Optional[str] = None
    top_k: int = Field(default=DEFAULT_TOP_K, ge=1, le=15)


class CrawlRequest(BaseModel):
    max_pages: int = Field(default=1000, ge=5, le=3500)
    max_pdfs: int = Field(default=200, ge=0, le=500)
    include_pdfs: bool = True
    reset_index: bool = True


def _update_crawl_state(patch: dict) -> None:
    with _crawl_lock:
        _crawl_state.update(patch)


def _run_crawl_job(req: CrawlRequest) -> None:
    try:
        crawler = SMVDUCrawler(
            base_url=TARGET_BASE_URL,
            max_pages=req.max_pages,
            max_pdfs=req.max_pdfs,
            include_pdfs=req.include_pdfs,
            progress_callback=_update_crawl_state,
        )
        documents = crawler.crawl()
        if not documents:
            _update_crawl_state({
                "running": False,
                "phase": "error",
                "message": "No documents were extracted from https://smvdu.ac.in/.",
                "error": "Empty crawl result",
                "finished_at": datetime.now(timezone.utc).isoformat(),
            })
            return

        total_chunks = vector_store.upsert_documents(
            documents,
            reset=req.reset_index,
            progress_callback=_update_crawl_state,
        )
        _update_crawl_state({
            "running": False,
            "phase": "completed",
            "message": (
                f"Completed! Indexed {total_chunks} chunks from {len(documents)} SMVDU documents "
                f"({sum(1 for d in documents if d.doc_type == 'webpage')} webpages, "
                f"{sum(1 for d in documents if d.doc_type == 'pdf')} PDFs)."
            ),
            "chunks_indexed": total_chunks,
            "total_chunks": total_chunks,
            "current_url": "",
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "error": None,
        })
    except Exception as exc:
        _update_crawl_state({
            "running": False,
            "phase": "error",
            "message": f"Crawl/indexing failed: {exc}",
            "error": str(exc),
            "finished_at": datetime.now(timezone.utc).isoformat(),
        })


@app.get("/api/health")
def health() -> dict:
    ollama_online, models = list_ollama_models()
    stats = vector_store.get_stats()
    return {
        "status": "ok",
        "ollama_online": ollama_online,
        "available_models": models,
        "default_model": DEFAULT_CHAT_MODEL if DEFAULT_CHAT_MODEL in models else (models[0] if models else DEFAULT_CHAT_MODEL),
        "chroma_chunks": stats["chunk_count"],
        "chroma_documents": stats["document_count"],
        "embed_backend": stats["embed_backend"],
    }


@app.post("/api/chat")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    history = [turn.model_dump() for turn in req.history]
    return StreamingResponse(
        rag_pipeline.stream_answer(
            question=req.message,
            history=history,
            model=req.model,
            top_k=req.top_k,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/kb/stats")
def kb_stats() -> dict:
    stats = vector_store.get_stats()
    with _crawl_lock:
        crawl_snapshot = dict(_crawl_state)
    return {
        **stats,
        "target_url": TARGET_BASE_URL,
        "crawl_status": crawl_snapshot,
    }


@app.post("/api/kb/crawl")
def start_crawl(req: CrawlRequest) -> dict:
    with _crawl_lock:
        if _crawl_state["running"]:
            raise HTTPException(status_code=409, detail="A crawl & indexing job is already running.")
        _crawl_state.update({
            "running": True,
            "phase": "starting",
            "message": "Starting SMVDU web crawl...",
            "pages_crawled": 0,
            "pdfs_parsed": 0,
            "failed_count": 0,
            "total_discovered": 0,
            "chunks_indexed": 0,
            "total_chunks": 0,
            "current_url": TARGET_BASE_URL,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "error": None,
        })

    thread = threading.Thread(target=_run_crawl_job, args=(req,), daemon=True)
    thread.start()
    return {"started": True, "status": dict(_crawl_state)}


@app.post("/api/kb/reindex")
def reindex_from_disk() -> dict:
    """Re-index previously crawled raw documents without hitting the network."""
    docs = load_crawled_documents()
    if not docs:
        raise HTTPException(status_code=404, detail="No cached raw documents found in data/raw/documents.json.")
    chunks = vector_store.upsert_documents(docs, reset=True)
    return {"reindexed": True, "documents": len(docs), "chunks": chunks}


@app.get("/api/kb/crawl/status")
def crawl_status() -> dict:
    with _crawl_lock:
        return dict(_crawl_state)


@app.get("/api/kb/search")
def semantic_search(
    q: str = Query(..., min_length=1, description="Search query"),
    top_k: int = Query(default=6, ge=1, le=20),
) -> dict:
    hits = vector_store.query(q, top_k=top_k)
    return {"query": q, "top_k": top_k, "results": hits}


# Serve built frontend assets when available (single-server presentation mode)
if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = FRONTEND_DIST_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        index_file = FRONTEND_DIST_DIR / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Frontend build not found")
