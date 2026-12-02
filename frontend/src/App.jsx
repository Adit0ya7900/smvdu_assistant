import React, { useEffect, useRef, useState } from "react";
import { MessageSquare, Plus } from "lucide-react";
import { fetchHealth, streamChat } from "./api";
import ChatView from "./components/ChatView";

function createSession() {
  return {
    id: `chat_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    title: "New chat",
    messages: [],
  };
}

export default function App() {
  const [sessions, setSessions] = useState([createSession()]);
  const [activeId, setActiveId] = useState(() => sessions[0].id);
  const [health, setHealth] = useState({
    ollama_online: false,
    default_model: "llama3:latest",
    chroma_documents: 0,
  });
  const [isStreaming, setIsStreaming] = useState(false);
  const abortRef = useRef(null);

  const activeSession =
    sessions.find((s) => s.id === activeId) || sessions[0];

  useEffect(() => {
    const load = async () => {
      try {
        const data = await fetchHealth();
        setHealth(data);
      } catch {
        // ignore transient startup
      }
    };
    load();
    const timer = setInterval(load, 15000);
    return () => clearInterval(timer);
  }, []);

  const handleNewChat = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
    // Reuse current empty chat if already blank
    if (activeSession && activeSession.messages.length === 0) return;
    const next = createSession();
    setSessions((prev) => [next, ...prev]);
    setActiveId(next.id);
  };

  const updateSessionMessages = (sessionId, updater, newTitle) => {
    setSessions((prev) =>
      prev.map((s) => {
        if (s.id !== sessionId) return s;
        return {
          ...s,
          title: newTitle ?? s.title,
          messages: updater(s.messages),
        };
      })
    );
  };

  const handleSend = async (prompt) => {
    const sessionId = activeSession.id;
    const userMsg = { id: `u_${Date.now()}`, role: "user", content: prompt };
    const botId = `a_${Date.now() + 1}`;
    const botMsg = {
      id: botId,
      role: "assistant",
      content: "",
      sources: [],
      streaming: true,
    };

    const historyPayload = activeSession.messages.map((m) => ({
      role: m.role,
      content: m.content,
    }));

    const titleIfFirst =
      activeSession.messages.length === 0
        ? prompt.slice(0, 38) + (prompt.length > 38 ? "..." : "")
        : undefined;

    updateSessionMessages(
      sessionId,
      (msgs) => [...msgs, userMsg, botMsg],
      titleIfFirst
    );
    setIsStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat({
        message: prompt,
        history: historyPayload,
        model: health.default_model,
        topK: 8,
        signal: controller.signal,
        onSources: (sources) => {
          updateSessionMessages(sessionId, (msgs) =>
            msgs.map((m) => (m.id === botId ? { ...m, sources } : m))
          );
        },
        onToken: (token) => {
          updateSessionMessages(sessionId, (msgs) =>
            msgs.map((m) =>
              m.id === botId ? { ...m, content: m.content + token } : m
            )
          );
        },
        onDone: () => {
          updateSessionMessages(sessionId, (msgs) =>
            msgs.map((m) => (m.id === botId ? { ...m, streaming: false } : m))
          );
        },
        onError: (errText) => {
          updateSessionMessages(sessionId, (msgs) =>
            msgs.map((m) =>
              m.id === botId
                ? {
                    ...m,
                    content: m.content || `Error: ${errText}`,
                    streaming: false,
                  }
                : m
            )
          );
        },
      });
    } catch (err) {
      if (err.name !== "AbortError") {
        updateSessionMessages(sessionId, (msgs) =>
          msgs.map((m) =>
            m.id === botId
              ? {
                  ...m,
                  content: m.content || `Request error: ${err.message}`,
                  streaming: false,
                }
              : m
          )
        );
      }
    } finally {
      updateSessionMessages(sessionId, (msgs) =>
        msgs.map((m) => (m.id === botId ? { ...m, streaming: false } : m))
      );
      setIsStreaming(false);
      abortRef.current = null;
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
  };

  return (
    <div className="chatgpt-shell">
      <aside className="cg-sidebar">
        <button type="button" className="cg-new-chat-btn" onClick={handleNewChat}>
          <Plus size={16} />
          New chat
        </button>

        <div className="cg-history-label">Chats</div>
        <div className="cg-history-list">
          {sessions.map((s) => (
            <button
              key={s.id}
              type="button"
              className={`cg-history-item ${s.id === activeSession.id ? "active" : ""}`}
              onClick={() => {
                if (!isStreaming) setActiveId(s.id);
              }}
            >
              <MessageSquare size={14} style={{ flexShrink: 0 }} />
              <span>{s.title}</span>
            </button>
          ))}
        </div>

        <div className="cg-sidebar-footer">
          <span className={`status-dot ${health.ollama_online ? "" : "offline"}`} />
          <span>
            {health.default_model} · {health.chroma_documents} docs
          </span>
        </div>
      </aside>

      <main className="cg-main">
        <header className="cg-header">
          <div className="cg-header-title">
            <span>SMVDU Assistant</span>
            <span className="cg-header-sub">smvdu.ac.in</span>
          </div>
          <button
            type="button"
            className="cg-action-link"
            onClick={handleNewChat}
            style={{ fontSize: 13 }}
          >
            <Plus size={15} /> New chat
          </button>
        </header>

        <ChatView
          messages={activeSession.messages}
          isStreaming={isStreaming}
          onSend={handleSend}
          onStop={handleStop}
        />
      </main>
    </div>
  );
}
