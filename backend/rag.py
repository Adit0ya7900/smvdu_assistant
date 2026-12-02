"""RAG orchestration layer connecting ChromaDB retrieval with Ollama generation."""

from __future__ import annotations

import json
import re
from typing import AsyncGenerator, Optional

import httpx

from backend.config import DEFAULT_CHAT_MODEL, DEFAULT_TOP_K, OLLAMA_BASE_URL
from backend.vectorstore import SMVDUVectorStore

SYSTEM_PROMPT = """You are the official SMVDU (Shri Mata Vaishno Devi University) Campus Knowledge Assistant.
You answer questions about SMVDU using ONLY the retrieved university documents provided in the CONTEXT section below.

Rules:
1. Ground every factual claim in the retrieved context and cite sources inline using [1], [2], etc. matching the numbered context snippets.
2. Be clear, structured, and helpful for students, faculty, and visitors (use bullet points or tables when listing programs, fees, dates, or facilities).
3. When official university pages or recent 2025/2026 notifications conflict with older archived news posts (for example, current Vice Chancellor, current fee structure, or latest cutoffs), prioritize the official current page or most recent academic year document and note any historical context if relevant.
4. If the retrieved context does not contain enough information to answer a question or part of a question, clearly state what is missing instead of guessing or fabricating facts.
5. Keep answers concise, accurate, and easy to read during a live campus presentation.
"""


def list_ollama_models(base_url: str = OLLAMA_BASE_URL) -> tuple[bool, list[str]]:
    """Return (ollama_online, chat_capable_model_names)."""
    try:
        resp = httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=4.0)
        if resp.status_code != 200:
            return False, []
        models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
        # Separate embedding-only models if possible while keeping at least everything if needed
        chat_models = [m for m in models if "embed" not in m.lower()]
        return True, chat_models or models
    except Exception:
        return False, []


def _build_context_block(hits: list[dict]) -> str:
    if not hits:
        return "NO RELEVANT DOCUMENTS FOUND IN CHROMADB."
    blocks: list[str] = []
    for idx, hit in enumerate(hits, start=1):
        blocks.append(
            f"[{idx}] Title: {hit['title']}\n"
            f"Type: {hit['doc_type'].upper()} | URL: {hit['url']} | Relevance: {hit['score']:.2f}\n"
            f"Content:\n{hit['content']}"
        )
    return "\n\n---\n\n".join(blocks)


def _rerank_hits(question: str, hits: list[dict]) -> list[dict]:
    """Boost hits matching explicit years/keywords in the query and prefer current 2024-2027 docs over old archives."""
    q_lower = question.lower()
    explicit_years = re.findall(r"\b20(?:1\d|2\d)(?:-\d{2,4})?\b", q_lower)
    q_terms = [
        t for t in re.findall(r"[a-z]{4,}", q_lower)
        if t not in {"what", "when", "where", "which", "about", "does", "have", "from", "with", "this", "that", "smvdu", "available", "there"}
    ]

    reranked: list[tuple[float, dict]] = []
    for hit in hits:
        base_score = float(hit.get("score", 0.0))
        title_low = (hit.get("title") or "").lower()
        url_low = (hit.get("url") or "").lower()
        content_low = (hit.get("content") or "")[:900].lower()
        header_blob = f"{title_low} {url_low}"
        full_blob = f"{header_blob} {content_low}"

        boost = 0.0
        # Exact year matching (e.g., 2026-27, 2025-26, 2026)
        if explicit_years:
            matched_year = False
            for yr in explicit_years:
                short_yr = yr.split("-")[0]
                if yr in header_blob or yr in content_low:
                    boost += 0.14
                    matched_year = True
                elif short_yr in header_blob or short_yr in content_low:
                    boost += 0.07
                    matched_year = True
            if not matched_year and any(f"20{y}" in header_blob for y in range(13, 23)):
                boost -= 0.08
        else:
            # General recency bias when no historical year was requested
            if any(y in header_blob or y in content_low for y in ("2026-27", "2026-2027", "2026", "2025-26", "2025")):
                boost += 0.05
            elif any(f"20{y}" in header_blob for y in range(13, 22)):
                boost -= 0.05

        # Keyword overlap in document title/URL
        for term in q_terms[:8]:
            if term in header_blob:
                boost += 0.025

        reranked.append((base_score + boost, hit))

    reranked.sort(key=lambda pair: pair[0], reverse=True)
    return [item[1] for item in reranked]


def _deduplicate_hits(hits: list[dict], max_per_doc: int = 2) -> list[dict]:
    """Ensure diversity across retrieved SMVDU pages/PDFs and collapse identical-content duplicates."""
    selected: list[dict] = []
    per_url_count: dict[str, int] = {}
    seen_fingerprints: set[str] = set()
    for hit in hits:
        url = hit.get("url", "")
        fingerprint = f"{(hit.get('title') or '')[:80]}::{(hit.get('content') or '')[:160]}"
        if fingerprint in seen_fingerprints:
            continue
        if per_url_count.get(url, 0) >= max_per_doc:
            continue
        seen_fingerprints.add(fingerprint)
        per_url_count[url] = per_url_count.get(url, 0) + 1
        selected.append(hit)
    return selected


class SMVDURagPipeline:
    """Coordinates retrieval from ChromaDB and streaming generation from Ollama."""

    def __init__(self, vector_store: SMVDUVectorStore) -> None:
        self.vector_store = vector_store
        self.ollama_url = OLLAMA_BASE_URL.rstrip("/")

    def retrieve(self, question: str, top_k: int = DEFAULT_TOP_K) -> list[dict]:
        # Fetch wider candidate pool, re-rank for query years/recency, and diversify across sources
        raw_hits = self.vector_store.query(question, top_k=max(40, top_k * 5))
        reranked = _rerank_hits(question, raw_hits)
        diversified = _deduplicate_hits(reranked, max_per_doc=2)
        return diversified[:top_k]

    def _build_messages(
        self,
        question: str,
        hits: list[dict],
        history: Optional[list[dict]] = None,
    ) -> list[dict]:
        context_block = _build_context_block(hits)
        messages: list[dict] = [
            {
                "role": "system",
                "content": f"{SYSTEM_PROMPT}\n\n=== RETRIEVED SMVDU CONTEXT ===\n{context_block}",
            }
        ]
        if history:
            for turn in history[-6:]:
                role = turn.get("role")
                content = (turn.get("content") or "").strip()
                if role in ("user", "assistant") and content:
                    messages.append({"role": role, "content": content})

        messages.append({
            "role": "user",
            "content": question,
        })
        return messages

    async def stream_answer(
        self,
        question: str,
        history: Optional[list[dict]] = None,
        model: Optional[str] = None,
        top_k: int = DEFAULT_TOP_K,
    ) -> AsyncGenerator[str, None]:
        """Yield SSE-formatted JSON events: sources, tokens, done, or error."""
        hits = self.retrieve(question, top_k=top_k)

        # Send retrieved ChromaDB sources immediately so the UI can render them
        yield f"data: {json.dumps({'type': 'sources', 'sources': hits})}\n\n"

        if not hits:
            fallback_msg = (
                "The SMVDU ChromaDB knowledge base is currently empty or no relevant documents "
                "matched your query. Please run the SMVDU web crawler from the **Knowledge Base** "
                "tab to index https://smvdu.ac.in/ first."
            )
            yield f"data: {json.dumps({'type': 'token', 'content': fallback_msg})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'model': model or DEFAULT_CHAT_MODEL})}\n\n"
            return

        chosen_model = model or DEFAULT_CHAT_MODEL
        online, available = list_ollama_models(self.ollama_url)
        if not online:
            yield f"data: {json.dumps({'type': 'error', 'message': 'Ollama is not reachable at ' + self.ollama_url + '. Please ensure Ollama is running (`ollama serve`).'})}\n\n"
            return

        if available and chosen_model not in available:
            chosen_model = available[0]

        messages = self._build_messages(question, hits, history=history)
        payload = {
            "model": chosen_model,
            "messages": messages,
            "stream": True,
            "options": {
                "temperature": 0.2,
                "num_ctx": 4096,
            },
        }

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
                async with client.stream("POST", f"{self.ollama_url}/api/chat", json=payload) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        err_text = body.decode(errors="ignore")
                        yield f"data: {json.dumps({'type': 'error', 'message': f'Ollama error ({resp.status_code}): {err_text}'})}\n\n"
                        return
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        token = chunk.get("message", {}).get("content", "")
                        if token:
                            yield f"data: {json.dumps({'type': 'token', 'content': token})}\n\n"
                        if chunk.get("done"):
                            break
            yield f"data: {json.dumps({'type': 'done', 'model': chosen_model})}\n\n"
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': f'Streaming failed: {exc}'})}\n\n"
