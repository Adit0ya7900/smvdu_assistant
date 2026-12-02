"""Fetch, OCR (when scanned), and index SMVDU holiday, academic calendar, and exam documents."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from backend.crawler import (
    CrawledDocument,
    extract_pdf_text,
    load_crawled_documents,
    save_crawled_documents,
)
from backend.vectorstore import SMVDUVectorStore

KEYWORDS = (
    "holiday", "calendar", "datesheet", "date-sheet", "date sheet",
    "timetable", "time-table", "time table", "exam", "schedule",
    "minor", "major", "vacation", "academic-rules", "regulations",
)


def main() -> int:
    existing_docs = load_crawled_documents()
    by_id = {d.doc_id: d for d in existing_docs}

    candidates: list[tuple[str, str, str]] = []
    seen_urls: set[str] = set()

    def add_candidate(url: str, title: str, src_page: str) -> None:
        if url in seen_urls:
            return
        seen_urls.add(url)
        candidates.append((url, title, src_page))

    with httpx.Client(follow_redirects=True, timeout=30.0) as client:
        for page_url in (
            "https://smvdu.ac.in/examination/",
            "https://smvdu.ac.in/academics/academic-calendar/",
            "https://smvdu.ac.in/notifications/",
        ):
            r = client.get(page_url)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "lxml")
            mc = soup.select_one("#kingster-page-wrapper") or soup
            for a in mc.find_all("a", href=True):
                href = urljoin(page_url, a["href"].strip())
                txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                low = (href + " " + txt).lower()
                if href.lower().endswith(".pdf") and any(k in low for k in KEYWORDS):
                    add_candidate(href, txt or href.rsplit("/", 1)[-1], page_url)

        drive_folders = [
            ("Holiday Calendar", "1TudxpWJBNL1PigwuUXVTwBx-U7an6gV-", "https://smvdu.ac.in/holiday-calendar/", True),
            ("Academic Calendar", "1NDsTbCJOEs6lXsOZ4380XuihkBO_7YBl", "https://smvdu.ac.in/academics/academic-calendar/", True),
            ("Academic Notifications", "1UmfIXE4nq55Hq770T_O5XkHpYL36FhGI", "https://smvdu.ac.in/notifications/academic-notifications/", False),
            ("Student Notifications", "1xjgpQYXw_lKFLTzNbbWf4YJgx3safj58", "https://smvdu.ac.in/notifications/student-notifications/", False),
            ("Office Orders/Circulars", "1LNYiz44KePJRCv2L72T32WT7FFpEK9Gh", "https://smvdu.ac.in/notifications/notifications-office-orders-circulars/", False),
        ]

        for _label, fid, src_page, include_all in drive_folders:
            resp = client.post(
                "https://smvdu.ac.in/wp-content/drive-cache/drive-cache.php",
                data={"folder_id": fid, "shared_drive_id": "0ADx9fyonsSn6Uk9PVA"},
            )
            if resp.status_code != 200:
                continue
            data = resp.json().get("data") or {}
            for file_id, fmeta in (data.get("files") or {}).items():
                if not isinstance(fmeta, dict):
                    continue
                fname = str(fmeta.get("name") or "")
                mime = str(fmeta.get("mime_type") or "")
                if not ("pdf" in mime.lower() or fname.lower().endswith(".pdf")):
                    continue
                if include_all or any(k in fname.lower() for k in KEYWORDS):
                    dl_url = f"https://drive.google.com/uc?export=download&id={file_id}"
                    add_candidate(dl_url, fname, src_page)

        print(f"Total holiday/calendar/exam PDF candidates found: {len(candidates)}", flush=True)
        new_or_updated: list[CrawledDocument] = []

        for idx, (url, label, src_page) in enumerate(candidates, start=1):
            doc_id = f"pdf_{hashlib.sha256(url.encode('utf-8')).hexdigest()[:16]}"
            if doc_id in by_id and len(by_id[doc_id].content) > 250:
                continue
            try:
                r = client.get(url, timeout=45.0)
                if r.status_code != 200 or len(r.content) > 25 * 1024 * 1024:
                    print(f"[{idx}/{len(candidates)}] SKIP HTTP {r.status_code}: {label[:60]}", flush=True)
                    continue
                title, pdf_text, page_count = extract_pdf_text(r.content, url, label)
                if len(pdf_text) < 60:
                    print(f"[{idx}/{len(candidates)}] EMPTY ({len(pdf_text)} chars): {label[:60]}", flush=True)
                    continue
                doc = CrawledDocument(
                    doc_id=doc_id,
                    url=url,
                    title=title,
                    doc_type="pdf",
                    content=pdf_text,
                    crawled_at=datetime.now(timezone.utc).isoformat(),
                    source_page=src_page,
                    page_count=page_count,
                    metadata={"char_count": len(pdf_text), "pages": page_count},
                )
                by_id[doc_id] = doc
                new_or_updated.append(doc)
                print(
                    f"[{idx}/{len(candidates)}] EXTRACTED ({page_count}p, {len(pdf_text)} chars): {title[:70]}",
                    flush=True,
                )
            except Exception as exc:
                print(f"[{idx}/{len(candidates)}] ERROR {label[:50]}: {exc}", flush=True)

    all_docs = list(by_id.values())
    save_crawled_documents(all_docs)
    print(f"\nSaved {len(all_docs)} total docs. Upserting {len(new_or_updated)} new/updated docs into ChromaDB...")
    if new_or_updated:
        store = SMVDUVectorStore()
        chunks = store.upsert_documents(new_or_updated, reset=False)
        stats = store.get_stats()
        print(
            f"Upserted {chunks} chunks! Total ChromaDB: {stats['chunk_count']} chunks across "
            f"{stats['document_count']} docs ({stats['webpage_count']} webpages, {stats['pdf_count']} PDFs)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
