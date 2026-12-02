#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "=== SMVDU Campus RAG Launcher ==="

if ! pgrep -x ollama >/dev/null 2>&1; then
  echo "Starting Ollama server in background..."
  ollama serve >/tmp/ollama_smvdu.log 2>&1 &
  sleep 2
fi

if [ ! -d ".venv" ]; then
  echo "Virtual environment not found. Please run setup first."
  exit 1
fi

if [ ! -d "frontend/dist" ]; then
  echo "Building React frontend..."
  npm --prefix frontend run build
fi

echo "Launching SMVDU Campus RAG on http://127.0.0.1:8000 ..."
exec .venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8000
