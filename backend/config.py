"""Configuration for the SMVDU Campus RAG Pipeline."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PDF_CACHE_DIR = DATA_DIR / "pdfs"
CHROMA_DIR = DATA_DIR / "chroma_db"
FRONTEND_DIST_DIR = BASE_DIR / "frontend" / "dist"

TARGET_BASE_URL = os.getenv("SMVDU_BASE_URL", "https://smvdu.ac.in/")
ALLOWED_DOMAIN = os.getenv("SMVDU_ALLOWED_DOMAIN", "smvdu.ac.in")

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
DEFAULT_CHAT_MODEL = os.getenv("OLLAMA_CHAT_MODEL", "llama3:latest")
DEFAULT_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")

CHROMA_COLLECTION_NAME = os.getenv("CHROMA_COLLECTION_NAME", "smvdu_knowledge_base")

CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "950"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "160"))
DEFAULT_TOP_K = int(os.getenv("DEFAULT_TOP_K", "8"))

for _directory in (DATA_DIR, RAW_DATA_DIR, PDF_CACHE_DIR, CHROMA_DIR):
    _directory.mkdir(parents=True, exist_ok=True)
