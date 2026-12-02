"""ChromaDB vector store, semantic chunker, and Ollama embedding adapter."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Callable, Optional

import chromadb
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
import httpx

from backend.config import (
    CHROMA_COLLECTION_NAME,
    CHROMA_DIR,
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    DEFAULT_EMBED_MODEL,
    OLLAMA_BASE_URL,
)
from backend.crawler import CrawledDocument


def split_text_into_chunks(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    chunk_overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """Split text into overlapping chunks preserving paragraphs and sentences."""
    clean = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]

    paragraphs = [p.strip() for p in re.split(r"\n\n+", clean) if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush_current() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for para in paragraphs:
        if len(para) > chunk_size:
            # Break large paragraphs on sentence boundaries or hard slices
            if current:
                flush_current()
            sentences = re.split(r"(?<=[.!?])\s+", para)
            buf = ""
            for sent in sentences:
                if len(sent) > chunk_size:
                    if buf:
                        chunks.append(buf.strip())
                        buf = ""
                    step = max(1, chunk_size - chunk_overlap)
                    for start in range(0, len(sent), step):
                        part = sent[start : start + chunk_size].strip()
                        if part:
                            chunks.append(part)
                elif len(buf) + len(sent) + 1 <= chunk_size:
                    buf = f"{buf} {sent}".strip() if buf else sent
                else:
                    if buf:
                        chunks.append(buf.strip())
                    overlap_tail = buf[-chunk_overlap:] if chunk_overlap > 0 and buf else ""
                    buf = f"{overlap_tail} {sent}".strip() if overlap_tail else sent
            if buf:
                chunks.append(buf.strip())
            continue

        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            prev = current
            flush_current()
            if chunk_overlap > 0 and prev:
                tail = prev[-chunk_overlap:].lstrip()
                # Snap overlap to a word boundary
                if " " in tail:
                    tail = tail.split(" ", 1)[1]
                if len(tail) + len(para) + 2 <= chunk_size:
                    current = f"{tail}\n\n{para}".strip()
                else:
                    current = para
            else:
                current = para

    flush_current()
    return chunks


class OllamaEmbedder:
    """Computes dense embeddings via Ollama's /api/embed endpoint."""

    def __init__(
        self,
        base_url: str = OLLAMA_BASE_URL,
        model: str = DEFAULT_EMBED_MODEL,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model

    def is_available(self) -> bool:
        try:
            resp = httpx.get(f"{self.base_url}/api/tags", timeout=5.0)
            if resp.status_code != 200:
                return False
            models = [m.get("name", "") for m in resp.json().get("models", [])]
            return any(m == self.model or m.startswith(f"{self.model}:") for m in models)
        except Exception:
            return False

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        # Safety truncation to stay within nomic-embed-text context window
        safe_texts = [t[:6000] for t in texts]
        resp = httpx.post(
            f"{self.base_url}/api/embed",
            json={"model": self.model, "input": safe_texts},
            timeout=120.0,
        )
        resp.raise_for_status()
        data = resp.json()
        embeddings = data.get("embeddings")
        if not embeddings or len(embeddings) != len(texts):
            raise RuntimeError(f"Unexpected embedding response from Ollama: {data.keys()}")
        return embeddings


class SMVDUVectorStore:
    """Persistent ChromaDB store for SMVDU documents."""

    def __init__(self) -> None:
        self.client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        self.ollama_embedder = OllamaEmbedder()
        self._onnx_fallback: Optional[DefaultEmbeddingFunction] = None

    def _active_backend_name(self) -> str:
        # Check existing collection metadata first so queries match index dimensions
        try:
            existing = self.client.get_collection(name=CHROMA_COLLECTION_NAME)
            meta = existing.metadata or {}
            if meta.get("embed_backend"):
                return str(meta["embed_backend"])
        except Exception:
            pass
        return f"ollama:{DEFAULT_EMBED_MODEL}" if self.ollama_embedder.is_available() else "chroma:onnx"

    def _get_onnx(self) -> DefaultEmbeddingFunction:
        if self._onnx_fallback is None:
            self._onnx_fallback = DefaultEmbeddingFunction()
        return self._onnx_fallback

    def _embed(self, texts: list[str], backend_name: str) -> list[list[float]]:
        if backend_name.startswith("ollama:"):
            return self.ollama_embedder.embed_texts(texts)
        return [list(map(float, vec)) for vec in self._get_onnx()(texts)]

    def _get_or_create_collection(self, backend_name: Optional[str] = None):
        backend = backend_name or self._active_backend_name()
        return self.client.get_or_create_collection(
            name=CHROMA_COLLECTION_NAME,
            metadata={
                "hnsw:space": "cosine",
                "embed_backend": backend,
            },
        )

    def reset(self) -> None:
        try:
            self.client.delete_collection(name=CHROMA_COLLECTION_NAME)
        except Exception:
            pass

    def upsert_documents(
        self,
        documents: list[CrawledDocument],
        reset: bool = True,
        batch_size: int = 48,
        progress_callback: Optional[Callable[[dict], None]] = None,
    ) -> int:
        """Chunk, embed, and store documents in ChromaDB. Returns total indexed chunks."""
        if reset:
            self.reset()

        backend_name = (
            f"ollama:{DEFAULT_EMBED_MODEL}"
            if self.ollama_embedder.is_available()
            else "chroma:onnx"
        )
        collection = self._get_or_create_collection(backend_name=backend_name)

        all_ids: list[str] = []
        all_texts: list[str] = []
        all_metas: list[dict] = []

        for doc in documents:
            chunks = split_text_into_chunks(doc.content)
            total = len(chunks)
            for idx, chunk in enumerate(chunks):
                chunk_id = f"{doc.doc_id}__c{idx}"
                enriched_text = f"Document: {doc.title}\nSource: {doc.url}\n\n{chunk}"
                all_ids.append(chunk_id)
                all_texts.append(enriched_text)
                all_metas.append({
                    "doc_id": doc.doc_id,
                    "title": doc.title[:300],
                    "url": doc.url,
                    "doc_type": doc.doc_type,
                    "chunk_index": idx,
                    "total_chunks": total,
                    "crawled_at": doc.crawled_at,
                })

        total_chunks = len(all_ids)
        for start in range(0, total_chunks, batch_size):
            end = min(start + batch_size, total_chunks)
            batch_texts = all_texts[start:end]
            embeddings = self._embed(batch_texts, backend_name)
            collection.upsert(
                ids=all_ids[start:end],
                documents=batch_texts,
                metadatas=all_metas[start:end],
                embeddings=embeddings,
            )
            if progress_callback:
                progress_callback({
                    "phase": "indexing",
                    "message": f"Indexing chunks into ChromaDB ({end}/{total_chunks})...",
                    "chunks_indexed": end,
                    "total_chunks": total_chunks,
                    "embed_backend": backend_name,
                })

        return total_chunks

    def query(self, query_text: str, top_k: int = 6) -> list[dict]:
        """Retrieve top-k semantically similar chunks from ChromaDB."""
        try:
            collection = self.client.get_collection(name=CHROMA_COLLECTION_NAME)
        except Exception:
            return []

        count = collection.count()
        if count == 0:
            return []

        backend_name = (collection.metadata or {}).get("embed_backend") or self._active_backend_name()
        q_emb = self._embed([query_text], str(backend_name))[0]
        n_results = min(max(1, top_k), count)

        res = collection.query(
            query_embeddings=[q_emb],
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )

        ids = res.get("ids", [[]])[0]
        docs = res.get("documents", [[]])[0]
        metas = res.get("metadatas", [[]])[0]
        distances = res.get("distances", [[]])[0]

        hits: list[dict] = []
        for chunk_id, doc_text, meta, dist in zip(ids, docs, metas, distances):
            # Cosine distance in [0, 2]; convert to intuitive 0..1 similarity score
            similarity = max(0.0, min(1.0, 1.0 - float(dist)))
            # Strip the synthetic Document/Source prefix when returning display snippet
            parts = doc_text.split("\n\n", 1)
            clean_chunk = parts[1] if len(parts) == 2 and parts[0].startswith("Document:") else doc_text
            hits.append({
                "chunk_id": chunk_id,
                "title": meta.get("title", "SMVDU Document"),
                "url": meta.get("url", ""),
                "doc_type": meta.get("doc_type", "webpage"),
                "chunk_index": meta.get("chunk_index", 0),
                "total_chunks": meta.get("total_chunks", 1),
                "score": round(similarity, 4),
                "content": clean_chunk,
                "raw_content": doc_text,
            })
        return hits

    def get_stats(self) -> dict:
        """Return collection stats and indexed source summaries."""
        try:
            collection = self.client.get_collection(name=CHROMA_COLLECTION_NAME)
        except Exception:
            return {
                "chunk_count": 0,
                "document_count": 0,
                "webpage_count": 0,
                "pdf_count": 0,
                "embed_backend": self._active_backend_name(),
                "sources": [],
            }

        total_chunks = collection.count()
        if total_chunks == 0:
            return {
                "chunk_count": 0,
                "document_count": 0,
                "webpage_count": 0,
                "pdf_count": 0,
                "embed_backend": (collection.metadata or {}).get("embed_backend", "unknown"),
                "sources": [],
            }

        # Fetch metadata to aggregate unique sources
        data = collection.get(include=["metadatas"])
        metas = data.get("metadatas") or []

        by_doc: dict[str, dict] = {}
        chunk_counts: dict[str, int] = defaultdict(int)
        for m in metas:
            doc_id = m.get("doc_id") or m.get("url", "unknown")
            chunk_counts[doc_id] += 1
            if doc_id not in by_doc:
                by_doc[doc_id] = {
                    "doc_id": doc_id,
                    "title": m.get("title", "Untitled"),
                    "url": m.get("url", ""),
                    "doc_type": m.get("doc_type", "webpage"),
                    "crawled_at": m.get("crawled_at", ""),
                }

        sources = []
        webpage_count = 0
        pdf_count = 0
        for doc_id, info in by_doc.items():
            info["chunk_count"] = chunk_counts[doc_id]
            sources.append(info)
            if info["doc_type"] == "pdf":
                pdf_count += 1
            else:
                webpage_count += 1

        sources.sort(key=lambda s: (0 if s["doc_type"] == "pdf" else 1, s["title"].lower()))
        return {
            "chunk_count": total_chunks,
            "document_count": len(sources),
            "webpage_count": webpage_count,
            "pdf_count": pdf_count,
            "embed_backend": (collection.metadata or {}).get("embed_backend", "unknown"),
            "sources": sources,
        }
