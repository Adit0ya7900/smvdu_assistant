export async function fetchHealth() {
  const res = await fetch("/api/health");
  if (!res.ok) throw new Error("Failed to check system health");
  return res.json();
}

export async function fetchKbStats() {
  const res = await fetch("/api/kb/stats");
  if (!res.ok) throw new Error("Failed to load knowledge base stats");
  return res.json();
}

export async function startCrawl(options) {
  const res = await fetch("/api/kb/crawl", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to start crawl");
  }
  return res.json();
}

export async function fetchCrawlStatus() {
  const res = await fetch("/api/kb/crawl/status");
  if (!res.ok) throw new Error("Failed to fetch crawl status");
  return res.json();
}

export async function semanticSearch(q, topK = 6) {
  const params = new URLSearchParams({ q, top_k: String(topK) });
  const res = await fetch(`/api/kb/search?${params.toString()}`);
  if (!res.ok) throw new Error("Search failed");
  return res.json();
}

export async function streamChat({ message, history, model, topK, onSources, onToken, onDone, onError, signal }) {
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message,
      history,
      model,
      top_k: topK,
    }),
    signal,
  });

  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || "Chat request failed");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const events = buffer.split("\n\n");
    buffer = events.pop() || "";

    for (const evt of events) {
      const line = evt
        .split("\n")
        .find((l) => l.startsWith("data: "));
      if (!line) continue;
      const jsonStr = line.slice(6).trim();
      if (!jsonStr) continue;
      let payload;
      try {
        payload = JSON.parse(jsonStr);
      } catch {
        continue;
      }
      if (payload.type === "sources") onSources?.(payload.sources || []);
      else if (payload.type === "token") onToken?.(payload.content || "");
      else if (payload.type === "done") onDone?.(payload);
      else if (payload.type === "error") onError?.(payload.message || "Unknown error");
    }
  }
}
