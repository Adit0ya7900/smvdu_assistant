# SMVDU Campus RAG Assistant

A complete Retrieval-Augmented Generation (RAG) pipeline and presentation-ready web application for **Shri Mata Vaishno Devi University (`https://smvdu.ac.in/`)**.

## Architecture

1. **Web Crawler & PDF Extractor (`backend/crawler.py`)**
   - Discovers university pages via `https://smvdu.ac.in/wp-sitemap.xml` and priority-guided recursive BFS crawling.
   - Extracts clean text, headings, and structured tables from HTML webpages.
   - Downloads and parses linked college PDFs (notices, syllabi, fee structures, calendars, brochures).
2. **ChromaDB Vector Store (`backend/vectorstore.py`)**
   - Splits extracted documents into overlapping semantic chunks (`CHUNK_SIZE=900`, `CHUNK_OVERLAP=150`).
   - Generates embeddings locally via Ollama (`nomic-embed-text`, with automatic ONNX fallback) and stores them persistently in `data/chroma_db/`.
3. **Ollama RAG Pipeline (`backend/rag.py`)**
   - Retrieves top-K diverse chunks from ChromaDB using cosine similarity.
   - Streams grounded answers from Ollama (`llama3:latest` or any installed model) with numbered inline citations `[1]`, `[2]`, etc.
4. **FastAPI + React Frontend (`backend/app.py`, `frontend/`)**
   - **Campus Chatbot**: Streaming Q&A with expandable ChromaDB source cards and presentation prompt starters.
   - **Knowledge Base & Crawler**: Live crawl trigger, progress tracker, and searchable document directory.
   - **Vector Search Inspector**: Inspect raw ChromaDB cosine similarity hits for any query.

## Quick Start

```bash
# 1. Crawl https://smvdu.ac.in/ and populate ChromaDB (optional if already indexed)
.venv/bin/python -m backend.ingest --max-pages 120 --max-pdfs 30

# 2. Launch the full-stack app (FastAPI + built React UI)
./run.sh
```

Then open **http://127.0.0.1:8000** in your browser.

## Development Mode

- Backend API: `.venv/bin/uvicorn backend.app:app --reload --port 8000`
- Frontend dev server: `npm --prefix frontend run dev` (proxies `/api` to port `8000`)
# smvdu_assistant
# smvdu_assistant
# smvdu_assistant
# smvdu_assistant
