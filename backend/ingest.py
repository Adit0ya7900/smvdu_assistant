"""CLI entrypoint to crawl https://smvdu.ac.in/ and populate ChromaDB."""

from __future__ import annotations

import argparse
import sys

from backend.config import TARGET_BASE_URL
from backend.crawler import SMVDUCrawler, load_crawled_documents
from backend.vectorstore import SMVDUVectorStore


def main() -> int:
    parser = argparse.ArgumentParser(description="Crawl SMVDU website and index into ChromaDB.")
    parser.add_argument("--max-pages", type=int, default=1000, help="Maximum HTML pages to crawl (default: 1000)")
    parser.add_argument("--max-pdfs", type=int, default=200, help="Maximum PDFs to parse (default: 200)")
    parser.add_argument("--concurrency", type=int, default=10, help="Concurrent HTTP workers (default: 10)")
    parser.add_argument("--no-pdfs", action="store_true", help="Skip downloading and parsing PDFs")
    parser.add_argument("--from-cache", action="store_true", help="Re-index data/raw/documents.json without crawling")
    parser.add_argument("--append", action="store_true", help="Append/upsert without resetting existing ChromaDB collection")
    args = parser.parse_args()

    def on_progress(state: dict) -> None:
        phase = state.get("phase", "")
        msg = state.get("message", "")
        url = state.get("current_url", "")
        if url:
            print(f"[{phase}] {msg} -> {url}", flush=True)
        else:
            print(f"[{phase}] {msg}", flush=True)

    if args.from_cache:
        docs = load_crawled_documents()
        if not docs:
            print("No cached documents found. Run without --from-cache first.", file=sys.stderr)
            return 1
        print(f"Loaded {len(docs)} cached documents from disk.")
    else:
        print(f"Starting SMVDU web crawl from {TARGET_BASE_URL} (max_pages={args.max_pages}, max_pdfs={args.max_pdfs})...")
        crawler = SMVDUCrawler(
            base_url=TARGET_BASE_URL,
            max_pages=args.max_pages,
            max_pdfs=args.max_pdfs,
            include_pdfs=not args.no_pdfs,
            concurrency=args.concurrency,
            progress_callback=on_progress,
        )
        docs = crawler.crawl()

    store = SMVDUVectorStore()
    total_chunks = store.upsert_documents(docs, reset=not args.append, progress_callback=on_progress)
    stats = store.get_stats()
    print(
        f"\nDone! ChromaDB now holds {stats['chunk_count']} chunks across "
        f"{stats['document_count']} documents ({stats['webpage_count']} webpages, {stats['pdf_count']} PDFs) "
        f"using embedding backend '{stats['embed_backend']}'."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
