import React, { useEffect, useMemo, useState } from "react";
import {
  Database,
  ExternalLink,
  FileText,
  Globe,
  Layers,
  Play,
  RefreshCw,
} from "lucide-react";
import { fetchCrawlStatus, fetchKbStats, startCrawl } from "../api";

export default function KnowledgeBaseView({ onStatsUpdated }) {
  const [stats, setStats] = useState(null);
  const [crawlStatus, setCrawlStatus] = useState(null);
  const [maxPages, setMaxPages] = useState(1000);
  const [maxPdfs, setMaxPdfs] = useState(200);
  const [includePdfs, setIncludePdfs] = useState(true);
  const [resetIndex, setResetIndex] = useState(true);
  const [filterText, setFilterText] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);

  const loadStats = async () => {
    try {
      const data = await fetchKbStats();
      setStats(data);
      setCrawlStatus(data.crawl_status);
      onStatsUpdated?.();
    } catch (err) {
      setError(err.message);
    }
  };

  useEffect(() => {
    loadStats();
  }, []);

  useEffect(() => {
    if (!crawlStatus?.running) return undefined;
    const timer = setInterval(async () => {
      try {
        const st = await fetchCrawlStatus();
        setCrawlStatus(st);
        if (!st.running) {
          loadStats();
        }
      } catch {
        // ignore transient poll error
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [crawlStatus?.running]);

  const handleStartCrawl = async () => {
    setError("");
    setStarting(true);
    try {
      const res = await startCrawl({
        max_pages: Number(maxPages) || 120,
        max_pdfs: Number(maxPdfs) || 30,
        include_pdfs: includePdfs,
        reset_index: resetIndex,
      });
      setCrawlStatus(res.status);
    } catch (err) {
      setError(err.message);
    } finally {
      setStarting(false);
    }
  };

  const filteredSources = useMemo(() => {
    const list = stats?.sources || [];
    const q = filterText.trim().toLowerCase();
    return list.filter((item) => {
      if (typeFilter !== "all" && item.doc_type !== typeFilter) return false;
      if (!q) return true;
      return (
        item.title.toLowerCase().includes(q) ||
        item.url.toLowerCase().includes(q)
      );
    });
  }, [stats, filterText, typeFilter]);

  return (
    <div className="page-scroll">
      <div className="page-inner">
        <div className="stats-grid">
          <div className="stat-card">
            <div className="stat-label"><Layers size={14} /> ChromaDB Chunks</div>
            <div className="stat-value">{(stats?.chunk_count ?? 0).toLocaleString()}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label"><Database size={14} /> Indexed Documents</div>
            <div className="stat-value">{(stats?.document_count ?? 0).toLocaleString()}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label"><Globe size={14} /> SMVDU Webpages</div>
            <div className="stat-value">{(stats?.webpage_count ?? 0).toLocaleString()}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label"><FileText size={14} /> Extracted PDFs</div>
            <div className="stat-value">{(stats?.pdf_count ?? 0).toLocaleString()}</div>
          </div>
        </div>

        <div className="card">
          <h3 className="card-title">
            <Globe size={18} /> Web Crawler &amp; ChromaDB Ingestion Pipeline
          </h3>
          <p className="card-sub">
            Discovers pages via <code>https://smvdu.ac.in/wp-sitemap.xml</code> and recursive link
            crawling, extracts clean text &amp; linked college PDFs, and indexes vector embeddings
            into ChromaDB ({stats?.embed_backend || "ollama:nomic-embed-text"}).
          </p>

          <div className="crawl-grid">
            <label className="field">
              Max HTML Pages
              <input
                type="number"
                min={5}
                max={3500}
                value={maxPages}
                onChange={(e) => setMaxPages(e.target.value)}
                disabled={crawlStatus?.running}
              />
            </label>
            <label className="field">
              Max PDF Documents
              <input
                type="number"
                min={0}
                max={500}
                value={maxPdfs}
                onChange={(e) => setMaxPdfs(e.target.value)}
                disabled={crawlStatus?.running || !includePdfs}
              />
            </label>
            <div className="field" style={{ justifyContent: "flex-end", gap: 10 }}>
              <label className="checkbox-field">
                <input
                  type="checkbox"
                  checked={includePdfs}
                  onChange={(e) => setIncludePdfs(e.target.checked)}
                  disabled={crawlStatus?.running}
                />
                Download &amp; parse PDFs
              </label>
              <label className="checkbox-field">
                <input
                  type="checkbox"
                  checked={resetIndex}
                  onChange={(e) => setResetIndex(e.target.checked)}
                  disabled={crawlStatus?.running}
                />
                Replace existing index
              </label>
            </div>
          </div>

          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleStartCrawl}
              disabled={crawlStatus?.running || starting}
            >
              <Play size={14} />
              {crawlStatus?.running ? "Crawling & Indexing..." : "Start Crawl & Index"}
            </button>
            <button type="button" className="btn" onClick={loadStats}>
              <RefreshCw size={14} /> Refresh Stats
            </button>
          </div>

          {error && (
            <div style={{ marginTop: 12, color: "var(--danger)", fontSize: 13 }}>{error}</div>
          )}

          {crawlStatus && (
            <div className="crawl-progress">
              <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 600 }}>
                <span>Status: {crawlStatus.phase?.toUpperCase()}</span>
                <span>
                  Pages: {crawlStatus.pages_crawled} | PDFs: {crawlStatus.pdfs_parsed} | Chunks:{" "}
                  {crawlStatus.chunks_indexed}
                </span>
              </div>
              <div style={{ marginTop: 4, color: "var(--text-secondary)" }}>
                {crawlStatus.message}
              </div>
              {crawlStatus.current_url && (
                <div className="progress-url">{crawlStatus.current_url}</div>
              )}
            </div>
          )}
        </div>

        <div className="card">
          <h3 className="card-title">Indexed SMVDU Documents ({filteredSources.length})</h3>
          <div className="table-toolbar">
            <input
              className="search-input"
              type="text"
              placeholder="Filter indexed pages and PDFs by title or URL..."
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
            />
            <button
              type="button"
              className={`btn ${typeFilter === "all" ? "btn-primary" : ""}`}
              onClick={() => setTypeFilter("all")}
            >
              All
            </button>
            <button
              type="button"
              className={`btn ${typeFilter === "webpage" ? "btn-primary" : ""}`}
              onClick={() => setTypeFilter("webpage")}
            >
              Webpages
            </button>
            <button
              type="button"
              className={`btn ${typeFilter === "pdf" ? "btn-primary" : ""}`}
              onClick={() => setTypeFilter("pdf")}
            >
              PDFs
            </button>
          </div>

          <div style={{ overflowX: "auto" }}>
            <table className="doc-table">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Document Title</th>
                  <th>Chunks</th>
                  <th>Source URL</th>
                </tr>
              </thead>
              <tbody>
                {filteredSources.length === 0 ? (
                  <tr>
                    <td colSpan={4} style={{ color: "var(--text-muted)", textAlign: "center", padding: 24 }}>
                      No matching documents indexed yet.
                    </td>
                  </tr>
                ) : (
                  filteredSources.slice(0, 150).map((doc) => (
                    <tr key={doc.doc_id}>
                      <td>
                        <span className={`source-tag ${doc.doc_type === "pdf" ? "pdf" : "webpage"}`}>
                          {doc.doc_type}
                        </span>
                      </td>
                      <td style={{ fontWeight: 500 }}>{doc.title}</td>
                      <td>{doc.chunk_count}</td>
                      <td>
                        <a className="doc-link" href={doc.url} target="_blank" rel="noreferrer">
                          {doc.url.replace("https://smvdu.ac.in", "") || "/"}
                          <ExternalLink size={11} style={{ marginLeft: 4, verticalAlign: "middle" }} />
                        </a>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
