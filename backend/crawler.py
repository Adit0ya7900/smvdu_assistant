"""Concurrent, sitemap-complete web crawler and PDF extractor for https://smvdu.ac.in/."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import threading
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urljoin, urldefrag, urlparse

import httpx
from bs4 import BeautifulSoup, Tag
from pypdf import PdfReader

from backend.config import ALLOWED_DOMAIN, PDF_CACHE_DIR, RAW_DATA_DIR, TARGET_BASE_URL

SKIP_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp",
    ".mp4", ".mp3", ".avi", ".mov", ".wmv", ".zip", ".rar", ".7z",
    ".tar", ".gz", ".css", ".js", ".woff", ".woff2", ".ttf", ".eot",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
}

SKIP_PATH_PREFIXES = (
    "/wp-admin",
    "/wp-login",
    "/wp-json",
    "/wp-includes",
    "/feed",
    "/xmlrpc.php",
    "/cart",
    "/checkout",
    "/my-account",
    "/category/",
    "/tag/",
    "/author/",
)

SKIP_PATH_PATTERNS = (
    re.compile(r"/page/\d+/?$"),
    re.compile(r"/attachment/"),
)

PRIORITY_KEYWORDS = (
    "about", "admission", "academics", "faculty", "school-of", "department",
    "fee", "placement", "curriculum", "syllabus", "calendar", "hostel",
    "library", "campus", "research", "vice-chancellor", "accreditation",
    "scholarship", "examination", "result", "contact", "rti", "nirf",
    "naac", "iqac", "program", "course", "btech", "mtech", "mba", "phd",
    "personnel", "ordinance", "statute", "convocation", "anti-ragging",
    "grievance", "nss", "ncc", "sports", "medical", "transport", "mess",
)


@dataclass
class CrawledDocument:
    """Represents a single crawled webpage or extracted PDF document."""

    doc_id: str
    url: str
    title: str
    doc_type: str  # "webpage" | "pdf"
    content: str
    crawled_at: str
    source_page: Optional[str] = None
    page_count: Optional[int] = None
    metadata: dict = field(default_factory=dict)


def _normalize_url(url: str) -> str:
    clean, _ = urldefrag(url.strip())
    parsed = urlparse(clean)
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    return f"{scheme}://{netloc}{path}" + (f"?{parsed.query}" if parsed.query else "")


def _is_allowed_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host = parsed.netloc.lower()
    if host != ALLOWED_DOMAIN and not host.endswith(f".{ALLOWED_DOMAIN}"):
        return False
    lower_path = parsed.path.lower()
    for prefix in SKIP_PATH_PREFIXES:
        if lower_path.startswith(prefix):
            return False
    for pat in SKIP_PATH_PATTERNS:
        if pat.search(lower_path):
            return False
    if "replytocom=" in parsed.query.lower():
        return False
    return True


def _url_priority(url: str) -> int:
    lower = url.lower()
    if lower.rstrip("/") in (TARGET_BASE_URL.rstrip("/"), "https://admission.smvdu.ac.in"):
        return 0
    if "admission.smvdu.ac.in" in lower:
        return 1
    for idx, kw in enumerate(PRIORITY_KEYWORDS):
        if kw in lower:
            return 2 + idx
    return 100


def _table_to_text(table: Tag) -> str:
    rows_out: list[str] = []
    for tr in table.find_all("tr"):
        cells = [
            re.sub(r"\s+", " ", cell.get_text(" ", strip=True))
            for cell in tr.find_all(["th", "td"])
        ]
        cells = [c for c in cells if c]
        if cells:
            rows_out.append(" | ".join(cells))
    return "\n".join(rows_out)


def extract_html_content(html: str, url: str) -> tuple[str, str, list[str], list[tuple[str, str]]]:
    """Extract (title, clean_text, page_links, pdf_links_with_labels) from HTML."""
    soup = BeautifulSoup(html, "lxml")

    # Skip empty WordPress media attachment pages
    body_classes = (soup.body.get("class") or []) if soup.body else []
    if "attachment" in body_classes and not soup.select_one("#kingster-page-wrapper"):
        return url, "", [], []

    # Title extraction
    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    h1 = soup.find("h1")
    if h1:
        h1_text = re.sub(r"\s+", " ", h1.get_text(" ", strip=True))
        if h1_text and (not title or len(h1_text) > 3):
            title = f"{h1_text} — {title}" if title and h1_text.lower() not in title.lower() else h1_text
    if not title:
        title = url

    # Remove navigation, header, footer, and boilerplate BEFORE extracting text & body PDFs
    # Keep all internal page links first so BFS discovers sub-pages everywhere
    page_links: list[str] = []
    nav_pdf_links: list[tuple[str, str]] = []
    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        abs_url = _normalize_url(urljoin(url, href))
        if not _is_allowed_url(abs_url):
            continue
        parsed = urlparse(abs_url)
        ext = Path(parsed.path.lower()).suffix
        if ext == ".pdf":
            label = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
            nav_pdf_links.append((abs_url, label or Path(parsed.path).name))
        elif ext not in SKIP_EXTENSIONS:
            page_links.append(abs_url)

    # Strip boilerplate & Kingster / Elementor mega-menus & footers
    for tag in soup.find_all(["script", "style", "noscript", "iframe", "svg", "form"]):
        tag.decompose()
    for selector in (
        "header", "footer", "nav",
        ".kingster-mobile-header-wrap", "#kingster-mobile-header", "#kingster-mobile-menu",
        ".kingster-navigation-bar-wrap", "#kingster-main-menu", ".kingster-top-bar",
        ".kingster-footer-wrapper", ".kingster-copyright-wrapper",
        ".kingster-breadcrumbs", "#pojo-a11y-toolbar",
        ".elementor-location-header", ".elementor-location-footer",
        ".ekit-template-content-header", ".ekit-template-content-footer",
        ".site-header", ".site-footer", ".menu", ".navigation",
        ".breadcrumb", ".breadcrumbs", ".cookie-notice",
        ".gtranslate_wrapper", "#wpadminbar", ".social-share", ".comments-area",
    ):
        for el in soup.select(selector):
            el.decompose()

    # Select main content container (Kingster page wrapper first)
    main_container = (
        soup.select_one("#kingster-page-wrapper")
        or soup.find("main")
        or soup.find("article")
        or soup.select_one(".entry-content")
        or soup.select_one("#content")
        or soup.body
        or soup
    )

    # Prioritize PDF links found inside main content over global menu PDFs
    body_pdf_links: list[tuple[str, str]] = []
    seen_body_pdfs: set[str] = set()
    for a_tag in main_container.find_all("a", href=True):
        href = a_tag["href"].strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        abs_url = _normalize_url(urljoin(url, href))
        if _is_allowed_url(abs_url) and Path(urlparse(abs_url).path.lower()).suffix == ".pdf":
            if abs_url not in seen_body_pdfs:
                seen_body_pdfs.add(abs_url)
                label = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
                body_pdf_links.append((abs_url, label or Path(urlparse(abs_url).path).name))

    pdf_links = body_pdf_links + [p for p in nav_pdf_links if p[0] not in seen_body_pdfs]

    # Convert tables to readable pipe-delimited rows
    for table in main_container.find_all("table"):
        table_text = _table_to_text(table)
        replacement = soup.new_string(f"\n{table_text}\n" if table_text else "\n")
        table.replace_with(replacement)

    lines: list[str] = []
    seen_lines: set[str] = set()
    block_tags = [
        "h1", "h2", "h3", "h4", "h5", "h6",
        "p", "li", "dt", "dd", "blockquote", "pre", "figcaption", "div",
    ]
    for block in main_container.find_all(block_tags):
        if block.name == "div" and block.find(["p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "div", "blockquote"]):
            continue
        text = re.sub(r"\s+", " ", block.get_text(" ", strip=True))
        if not text or len(text) < 2:
            continue
        if text in seen_lines:
            continue
        seen_lines.add(text)
        classes = " ".join(block.get("class") or [])
        if block.name in ("h1", "h2", "h3", "h4", "h5", "h6") or "accordion-item-title" in classes or "tab-item-title" in classes:
            lines.append(f"\n## {text}")
        elif block.name == "li":
            lines.append(f"- {text}")
        else:
            lines.append(text)

    clean_text = "\n".join(lines).strip() if lines else re.sub(r"\s+", " ", main_container.get_text(" ", strip=True))

    meta_desc = soup.find("meta", attrs={"name": "description"})
    if meta_desc and meta_desc.get("content"):
        desc = meta_desc["content"].strip()
        if desc and desc not in clean_text:
            clean_text = f"{desc}\n\n{clean_text}"

    clean_text = re.sub(r"\n{3,}", "\n\n", clean_text).strip()
    return title, clean_text, page_links, pdf_links


def _humanize_pdf_filename(url: str) -> str:
    stem = Path(urlparse(url).path).stem
    cleaned = re.sub(r"[-_]+", " ", stem).strip()
    return cleaned.title() if cleaned else "SMVDU Document"


OCR_BIN_PATH = Path(__file__).resolve().parent / "pdf_ocr"


def _ocr_pdf_file(pdf_path: Path) -> str:
    """Run native Apple Vision OCR fallback on scanned PDFs when available."""
    if not OCR_BIN_PATH.exists():
        return ""
    try:
        proc = subprocess.run(
            [str(OCR_BIN_PATH), str(pdf_path)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout.strip()
    except Exception:
        pass
    return ""


def extract_pdf_text(pdf_bytes: bytes, url: str, fallback_title: str) -> tuple[str, str, int]:
    """Save PDF bytes to cache and extract text across all pages (with OCR fallback for scanned PDFs)."""
    url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    filename = Path(urlparse(url).path).name or f"{url_hash}.pdf"
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", filename)
    if not safe_name.lower().endswith(".pdf"):
        safe_name = f"{safe_name}.pdf"
    pdf_path = PDF_CACHE_DIR / f"{url_hash}_{safe_name}"
    pdf_path.write_bytes(pdf_bytes)

    reader = PdfReader(str(pdf_path))
    pages_text: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            page_txt = page.extract_text() or ""
        except Exception:
            page_txt = ""
        page_txt = re.sub(r"[ \t]+", " ", page_txt)
        page_txt = re.sub(r"\n{3,}", "\n\n", page_txt).strip()
        if page_txt:
            pages_text.append(f"[Page {idx}]\n{page_txt}")

    joined_text = "\n\n".join(pages_text).strip()
    min_expected_chars = 60 * max(1, min(len(reader.pages), 5))
    if len(joined_text) < min_expected_chars:
        ocr_text = _ocr_pdf_file(pdf_path)
        if len(ocr_text) > len(joined_text):
            joined_text = ocr_text

    clean_fallback = fallback_title.strip()
    if not clean_fallback or clean_fallback.lower() in {"download", "download pdf", "click here", "view", "pdf", "link", "read more"}:
        clean_fallback = _humanize_pdf_filename(url)

    title = clean_fallback
    if reader.metadata and reader.metadata.title:
        meta_title = str(reader.metadata.title).strip()
        if len(meta_title) > 3 and meta_title.lower() not in {"untitled", "download"}:
            title = f"{meta_title} ({clean_fallback})" if clean_fallback.lower() not in meta_title.lower() else meta_title

    return title, joined_text, len(reader.pages)


class SMVDUCrawler:
    """Concurrent sitemap-complete + BFS web crawler for https://smvdu.ac.in/."""

    def __init__(
        self,
        base_url: str = TARGET_BASE_URL,
        max_pages: int = 1000,
        max_pdfs: int = 200,
        include_pdfs: bool = True,
        concurrency: int = 10,
        progress_callback: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self.base_url = _normalize_url(base_url)
        self.max_pages = max_pages
        self.max_pdfs = max_pdfs
        self.include_pdfs = include_pdfs
        self.concurrency = concurrency
        self.progress_callback = progress_callback
        self.headers = {
            "User-Agent": "SMVDU-Campus-RAG-Crawler/2.0 (+https://smvdu.ac.in/)",
            "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
        }

    def _emit(self, state: dict) -> None:
        if self.progress_callback:
            self.progress_callback(state)

    def _discover_sitemap_urls(self, client: httpx.Client) -> list[str]:
        """Collect all pages, faculty personnel, and post URLs from wp-sitemap.xml."""
        ordered_groups: list[list[str]] = [[], [], []]  # [pages, personnel, posts]
        sitemap_index_url = urljoin(self.base_url, "/wp-sitemap.xml")
        try:
            resp = client.get(sitemap_index_url, timeout=20.0)
            if resp.status_code != 200:
                return []
            root = ET.fromstring(resp.text)
            ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
            sub_sitemaps = [loc.text.strip() for loc in root.findall(".//sm:loc", ns) if loc.text]
            for sub_url in sub_sitemaps:
                if "taxonomies" in sub_url:
                    continue
                try:
                    sub_resp = client.get(sub_url, timeout=20.0)
                    if sub_resp.status_code != 200:
                        continue
                    sub_root = ET.fromstring(sub_resp.text)
                    urls = [
                        _normalize_url(loc.text)
                        for loc in sub_root.findall(".//sm:loc", ns)
                        if loc.text and _is_allowed_url(_normalize_url(loc.text))
                    ]
                    if "posts-page" in sub_url:
                        ordered_groups[0].extend(urls)
                    elif "personnel" in sub_url:
                        ordered_groups[1].extend(urls)
                    else:
                        ordered_groups[2].extend(urls)
                except Exception:
                    continue
        except Exception:
            pass

        # Guarantee every core page & faculty page is seeded before news posts
        ordered_groups[0].sort(key=_url_priority)
        ordered_groups[1].sort()
        ordered_groups[2].sort(key=_url_priority)
        return ordered_groups[0] + ordered_groups[1] + ordered_groups[2]

    def _discover_drive_pdfs(
        self,
        client: httpx.Client,
        html: str,
        seen_folders: set[str],
        lock: threading.Lock,
    ) -> list[tuple[str, str]]:
        """Resolve SMVDU drive-cache.php Google Drive folders embedded in pages."""
        folder_ids = re.findall(r'FOLDER_ID\s*=\s*"([^"]+)"', html)
        shared_ids = re.findall(r'SHARED_DRIVE_ID\s*=\s*"([^"]+)"', html)
        shared_id = shared_ids[0] if shared_ids else "0ADx9fyonsSn6Uk9PVA"
        out: list[tuple[str, str]] = []

        for fid in folder_ids:
            with lock:
                if fid in seen_folders:
                    continue
                seen_folders.add(fid)
            try:
                resp = client.post(
                    urljoin(self.base_url, "/wp-content/drive-cache/drive-cache.php"),
                    data={"folder_id": fid, "shared_drive_id": shared_id},
                    timeout=20.0,
                )
                if resp.status_code != 200:
                    continue
                data = (resp.json().get("data") or {})
                for file_id, fmeta in (data.get("files") or {}).items():
                    if not isinstance(fmeta, dict):
                        continue
                    fname = str(fmeta.get("name") or "")
                    mime = str(fmeta.get("mime_type") or "")
                    if "pdf" in mime.lower() or fname.lower().endswith(".pdf"):
                        dl_url = f"https://drive.google.com/uc?export=download&id={file_id}"
                        out.append((dl_url, fname or f"{file_id}.pdf"))
            except Exception:
                continue
        return out

    def crawl(self) -> list[CrawledDocument]:
        """Run concurrent crawl across pages, faculty profiles, posts, and PDFs."""
        documents: list[CrawledDocument] = []
        seen_doc_ids: set[str] = set()
        visited_urls: set[str] = set()
        queued_urls: set[str] = set()
        frontier: list[str] = []
        pdf_candidates: list[tuple[str, str, str]] = []  # (pdf_url, label, source_page)
        seen_pdfs: set[str] = set()
        seen_drive_folders: set[str] = set()
        failed_count = 0
        lock = threading.Lock()

        self._emit({
            "phase": "discovering",
            "message": "Discovering all SMVDU pages, faculty profiles, and posts via sitemap...",
            "pages_crawled": 0,
            "pdfs_parsed": 0,
            "failed_count": 0,
            "total_discovered": 0,
            "current_url": self.base_url,
        })

        limits = httpx.Limits(max_connections=self.concurrency * 2, max_keepalive_connections=self.concurrency)
        with httpx.Client(headers=self.headers, follow_redirects=True, timeout=25.0, limits=limits) as client:
            sitemap_urls = self._discover_sitemap_urls(client)
            seed_urls = [self.base_url, "https://admission.smvdu.ac.in/"] + sitemap_urls
            for u in seed_urls:
                norm = _normalize_url(u)
                if norm not in queued_urls and _is_allowed_url(norm):
                    queued_urls.add(norm)
                    frontier.append(norm)

            def fetch_one_page(url: str) -> tuple[str, Optional[CrawledDocument], list[str], list[tuple[str, str]], bool]:
                try:
                    resp = client.get(url)
                    ct = resp.headers.get("content-type", "").lower()
                    if resp.status_code != 200:
                        return url, None, [], [], True
                    if "application/pdf" in ct:
                        label = Path(urlparse(url).path).name or "SMVDU PDF"
                        return url, None, [], [(str(resp.url), label)], False
                    if "text/html" not in ct:
                        return url, None, [], [], False

                    final_url = _normalize_url(str(resp.url))
                    title, clean_text, page_links, pdf_links = extract_html_content(resp.text, final_url)
                    if self.include_pdfs and "drive-cache.php" in resp.text:
                        drive_pdfs = self._discover_drive_pdfs(client, resp.text, seen_drive_folders, lock)
                        pdf_links = drive_pdfs + pdf_links
                    doc = None
                    if len(clean_text) >= 100:
                        doc_id = f"page_{hashlib.sha256(final_url.encode('utf-8')).hexdigest()[:16]}"
                        doc = CrawledDocument(
                            doc_id=doc_id,
                            url=final_url,
                            title=title,
                            doc_type="webpage",
                            content=clean_text,
                            crawled_at=datetime.now(timezone.utc).isoformat(),
                            metadata={"char_count": len(clean_text)},
                        )
                    return url, doc, page_links, pdf_links, False
                except Exception:
                    return url, None, [], [], True

            # Concurrent BFS wave crawling up to max_pages
            cursor = 0
            with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
                while cursor < len(frontier) and len(visited_urls) < self.max_pages:
                    remaining = self.max_pages - len(visited_urls)
                    batch: list[str] = []
                    while cursor < len(frontier) and len(batch) < min(self.concurrency * 2, remaining):
                        cand = frontier[cursor]
                        cursor += 1
                        if cand not in visited_urls:
                            visited_urls.add(cand)
                            batch.append(cand)
                    if not batch:
                        break

                    futures = [pool.submit(fetch_one_page, u) for u in batch]
                    for fut in as_completed(futures):
                        url, doc, page_links, pdf_links, failed = fut.result()
                        if failed:
                            failed_count += 1
                        if doc and doc.doc_id not in seen_doc_ids:
                            seen_doc_ids.add(doc.doc_id)
                            documents.append(doc)

                        # Insert high-priority discovered links (e.g. admission.smvdu.ac.in subpages) ahead of old posts
                        high_prio: list[str] = []
                        normal_prio: list[str] = []
                        for lnk in page_links:
                            if lnk not in queued_urls and lnk not in visited_urls:
                                queued_urls.add(lnk)
                                if _url_priority(lnk) < 30:
                                    high_prio.append(lnk)
                                else:
                                    normal_prio.append(lnk)
                        if high_prio:
                            frontier[cursor:cursor] = high_prio
                        if normal_prio:
                            frontier.extend(normal_prio)

                        if self.include_pdfs:
                            for pdf_url, label in pdf_links:
                                if pdf_url not in seen_pdfs:
                                    seen_pdfs.add(pdf_url)
                                    pdf_candidates.append((pdf_url, label, url))

                    self._emit({
                        "phase": "crawling_pages",
                        "message": f"Crawled {len(visited_urls)}/{self.max_pages} URLs ({len(documents)} rich pages extracted)...",
                        "pages_crawled": len(documents),
                        "pdfs_parsed": 0,
                        "failed_count": failed_count,
                        "total_discovered": len(queued_urls),
                        "current_url": batch[-1],
                    })

            # Concurrent PDF download & text extraction
            if self.include_pdfs and pdf_candidates and self.max_pdfs > 0:
                pdf_candidates.sort(key=lambda item: _url_priority(f"{item[0]} {item[1]}"))
                selected_pdfs = pdf_candidates[: self.max_pdfs]
                pdfs_done = 0

                def fetch_one_pdf(item: tuple[str, str, str]) -> Optional[CrawledDocument]:
                    pdf_url, label, source_page = item
                    try:
                        resp = client.get(pdf_url, timeout=35.0)
                        if resp.status_code != 200 or len(resp.content) > 25 * 1024 * 1024:
                            return None
                        title, pdf_text, page_count = extract_pdf_text(resp.content, pdf_url, label)
                        if len(pdf_text) < 80:
                            return None
                        doc_id = f"pdf_{hashlib.sha256(pdf_url.encode('utf-8')).hexdigest()[:16]}"
                        return CrawledDocument(
                            doc_id=doc_id,
                            url=pdf_url,
                            title=title,
                            doc_type="pdf",
                            content=pdf_text,
                            crawled_at=datetime.now(timezone.utc).isoformat(),
                            source_page=source_page,
                            page_count=page_count,
                            metadata={"char_count": len(pdf_text), "pages": page_count},
                        )
                    except Exception:
                        return None

                with ThreadPoolExecutor(max_workers=min(6, self.concurrency)) as pool:
                    futures = {pool.submit(fetch_one_pdf, item): item[0] for item in selected_pdfs}
                    for fut in as_completed(futures):
                        pdf_url = futures[fut]
                        res_doc = fut.result()
                        with lock:
                            pdfs_done += 1
                            if res_doc and res_doc.doc_id not in seen_doc_ids:
                                seen_doc_ids.add(res_doc.doc_id)
                                documents.append(res_doc)
                            else:
                                failed_count += 1
                        if pdfs_done % 5 == 0 or pdfs_done == len(selected_pdfs):
                            self._emit({
                                "phase": "parsing_pdfs",
                                "message": f"Parsed {pdfs_done}/{len(selected_pdfs)} SMVDU PDFs...",
                                "pages_crawled": sum(1 for d in documents if d.doc_type == "webpage"),
                                "pdfs_parsed": sum(1 for d in documents if d.doc_type == "pdf"),
                                "failed_count": failed_count,
                                "total_discovered": len(queued_urls),
                                "current_url": pdf_url,
                            })

        save_crawled_documents(documents)
        self._emit({
            "phase": "crawled",
            "message": f"Crawled {len(documents)} documents ({sum(1 for d in documents if d.doc_type == 'webpage')} pages, {sum(1 for d in documents if d.doc_type == 'pdf')} PDFs).",
            "pages_crawled": sum(1 for d in documents if d.doc_type == "webpage"),
            "pdfs_parsed": sum(1 for d in documents if d.doc_type == "pdf"),
            "failed_count": failed_count,
            "total_discovered": len(queued_urls),
            "current_url": "",
        })
        return documents


def save_crawled_documents(documents: list[CrawledDocument]) -> Path:
    """Persist raw crawled documents as JSON for inspection and re-indexing."""
    out_path = RAW_DATA_DIR / "documents.json"
    payload = [asdict(doc) for doc in documents]
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path


def load_crawled_documents() -> list[CrawledDocument]:
    """Load previously crawled documents from disk."""
    in_path = RAW_DATA_DIR / "documents.json"
    if not in_path.exists():
        return []
    raw = json.loads(in_path.read_text(encoding="utf-8"))
    return [CrawledDocument(**item) for item in raw]
