import React, { useState } from "react";
import { ExternalLink, Search } from "lucide-react";
import { semanticSearch } from "../api";

export default function InspectorView({ topK }) {
  const [query, setQuery] = useState("B.Tech Computer Science eligibility and fee structure");
  const [results, setResults] = useState([]);
  const [loading, setLoading] = useState(false);
  const [searchedQuery, setSearchedQuery] = useState("");
  const [error, setError] = useState("");

  const runSearch = async (e) => {
    e?.preventDefault();
    if (!query.trim()) return;
    setLoading(true);
    setError("");
    try {
      const data = await semanticSearch(query.trim(), topK);
      setResults(data.results || []);
      setSearchedQuery(data.query);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="page-scroll">
      <div className="page-inner">
        <div className="card">
          <h3 className="card-title">
            <Search size={18} /> ChromaDB Semantic Retrieval Inspector
          </h3>
          <p className="card-sub">
            Inspect raw vector similarity matches retrieved from ChromaDB before Ollama generates
            an answer. Great for demonstrating the Retrieval step of RAG during presentations.
          </p>
          <form onSubmit={runSearch} style={{ display: "flex", gap: 10 }}>
            <input
              className="search-input"
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Enter a semantic search query..."
            />
            <button type="submit" className="btn btn-primary" disabled={loading || !query.trim()}>
              <Search size={14} /> {loading ? "Searching..." : `Search Top-${topK}`}
            </button>
          </form>
          {error && <div style={{ marginTop: 10, color: "var(--danger)", fontSize: 13 }}>{error}</div>}
        </div>

        {searchedQuery && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {results.length === 0 ? (
              <div className="card">No matching chunks found in ChromaDB.</div>
            ) : (
              results.map((hit, idx) => (
                <div key={hit.chunk_id} className="card">
                  <div className="source-header" style={{ marginBottom: 8 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span className={`source-tag ${hit.doc_type === "pdf" ? "pdf" : "webpage"}`}>
                        Rank #{idx + 1} · {hit.doc_type}
                      </span>
                      <strong style={{ fontSize: 14, color: "var(--navy-900)" }}>{hit.title}</strong>
                    </div>
                    <span className="source-score">
                      Cosine Similarity: {(hit.score * 100).toFixed(1)}%
                    </span>
                  </div>
                  <div style={{ fontSize: 12, marginBottom: 10 }}>
                    <a className="doc-link" href={hit.url} target="_blank" rel="noreferrer">
                      {hit.url} <ExternalLink size={11} />
                    </a>
                    <span style={{ color: "var(--text-muted)", marginLeft: 10 }}>
                      Chunk {hit.chunk_index + 1} of {hit.total_chunks}
                    </span>
                  </div>
                  <pre
                    style={{
                      margin: 0,
                      whiteSpace: "pre-wrap",
                      fontFamily: "inherit",
                      fontSize: 13.5,
                      lineHeight: 1.55,
                      background: "#f8fafc",
                      padding: 12,
                      borderRadius: 8,
                      border: "1px solid var(--border-subtle)",
                    }}
                  >
                    {hit.content}
                  </pre>
                </div>
              ))
            )}
          </div>
        )}
      </div>
    </div>
  );
}
