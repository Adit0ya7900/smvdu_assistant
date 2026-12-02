# SMVDU Campus RAG Assistant

A Retrieval-Augmented Generation (RAG) chatbot and knowledge pipeline for **Shri Mata Vaishno Devi University (`https://smvdu.ac.in/`)** built with **FastAPI**, **ChromaDB**, **Ollama**, and **React**.

## Architecture

1. **Web Crawler & PDF Extractor (`backend/crawler.py`, `backend/sync_special_docs.py`)**
   - Discovers pages from `https://smvdu.ac.in/wp-sitemap.xml` and recursively crawls internal links, stripping navigation/footer boilerplate.
   - Resolves embedded Google Drive folders (`/wp-content/drive-cache/drive-cache.php`) for holiday lists, academic calendars, and notices.
   - Extracts text from HTML tables and PDFs via `pypdf`, with an optional native macOS Apple Vision OCR helper (`backend/ocr.swift`) for scanned notice PDFs.
2. **ChromaDB Vector Store (`backend/vectorstore.py`)**
   - Splits extracted documents into overlapping chunks (`CHUNK_SIZE=950`, `CHUNK_OVERLAP=160`).
   - Generates embeddings locally via Ollama (`nomic-embed-text`, with automatic ONNX fallback) and persists them in `data/chroma_db/`.
3. **Ollama RAG Pipeline (`backend/rag.py`)**
   - Retrieves top-K diverse chunks from ChromaDB using cosine similarity with recency/year-aware re-ranking.
   - Streams grounded answers from Ollama (`llama3:latest` or any installed model) with inline source citations `[1]`, `[2]`, etc.
4. **FastAPI + ChatGPT-Style Frontend (`backend/app.py`, `frontend/`)**
   - Minimal ChatGPT-style interface with session chat history, **New chat**, streaming Markdown responses, and collapsible source links.

## Setup & Quick Start

```bash
# 1. Create Python virtual environment & install backend dependencies
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. (macOS optional) Compile native Apple Vision OCR helper for scanned PDFs
swiftc -O backend/ocr.swift -o backend/pdf_ocr

# 3. Install frontend dependencies & build production bundle
npm --prefix frontend install
npm --prefix frontend run build

# 4. Pull Ollama models
ollama pull llama3
ollama pull nomic-embed-text

# 5. Crawl https://smvdu.ac.in/ and populate ChromaDB
.venv/bin/python -m backend.ingest --max-pages 1200 --max-pdfs 200
.venv/bin/python -m backend.sync_special_docs

# 6. Launch the app (FastAPI + built React UI)
./run.sh
```

Then open **http://127.0.0.1:8000** in your browser.

## Development Mode

- Backend API: `.venv/bin/uvicorn backend.app:app --reload --port 8000`
- Frontend dev server: `npm --prefix frontend run dev` (proxies `/api` to port `8000`)
