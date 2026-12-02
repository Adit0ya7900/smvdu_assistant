import React, { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowUp,
  Check,
  Copy,
  ExternalLink,
  GraduationCap,
  Square,
} from "lucide-react";

const SAMPLE_PROMPTS = [
  "What programs and schools does SMVDU offer?",
  "What is the 2026–27 fee structure for B.Tech, M.Tech, and M.Sc.?",
  "Tell me about SMVDU hostels, library, and campus life.",
  "Who is the Vice Chancellor and what rankings does SMVDU hold?",
];

export default function ChatView({ messages, isStreaming, onSend, onStop }) {
  const [input, setInput] = useState("");
  const [copiedId, setCopiedId] = useState(null);
  const [openSources, setOpenSources] = useState({});
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isStreaming]);

  const submit = (text) => {
    const trimmed = (text ?? input).trim();
    if (!trimmed || isStreaming) return;
    setInput("");
    onSend(trimmed);
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const copyText = async (id, content) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1500);
    } catch {
      // ignore
    }
  };

  const toggleSources = (id) => {
    setOpenSources((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <>
      <div className="cg-messages">
        {messages.length === 0 ? (
          <div className="cg-empty">
            <h1>SMVDU Campus Assistant</h1>
            <p>Ask any question about Shri Mata Vaishno Devi University.</p>
            <div className="cg-suggestions">
              {SAMPLE_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="cg-suggestion-btn"
                  onClick={() => submit(prompt)}
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="cg-thread">
            {messages.map((msg) =>
              msg.role === "user" ? (
                <div key={msg.id} className="cg-msg-user">
                  <div className="cg-msg-user-bubble">{msg.content}</div>
                </div>
              ) : (
                <div key={msg.id} className="cg-msg-bot">
                  <div className="cg-bot-avatar">
                    <GraduationCap size={16} />
                  </div>
                  <div className="cg-bot-body">
                    {msg.content ? (
                      <>
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {msg.content}
                        </ReactMarkdown>
                        {!msg.streaming && (
                          <div className="cg-msg-actions">
                            <button
                              type="button"
                              className="cg-action-link"
                              onClick={() => copyText(msg.id, msg.content)}
                            >
                              {copiedId === msg.id ? <Check size={13} /> : <Copy size={13} />}
                              {copiedId === msg.id ? "Copied" : "Copy"}
                            </button>
                            {msg.sources?.length > 0 && (
                              <button
                                type="button"
                                className="cg-action-link"
                                onClick={() => toggleSources(msg.id)}
                              >
                                {openSources[msg.id]
                                  ? "Hide sources"
                                  : `Sources (${msg.sources.length})`}
                              </button>
                            )}
                          </div>
                        )}
                        {openSources[msg.id] && msg.sources?.length > 0 && (
                          <div className="cg-sources-pills">
                            {msg.sources.map((src, idx) => (
                              <a
                                key={src.chunk_id || idx}
                                className="cg-source-pill"
                                href={src.url}
                                target="_blank"
                                rel="noreferrer"
                                title={src.title}
                              >
                                <span>
                                  [{idx + 1}] {src.title}
                                </span>
                                <ExternalLink size={11} style={{ flexShrink: 0 }} />
                              </a>
                            ))}
                          </div>
                        )}
                      </>
                    ) : (
                      <div className="typing-dots">
                        <span />
                        <span />
                        <span />
                      </div>
                    )}
                  </div>
                </div>
              )
            )}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      <div className="cg-composer-area">
        <form
          className="cg-composer-box"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <textarea
            className="cg-textarea"
            rows={1}
            placeholder="Message SMVDU Assistant..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          {isStreaming ? (
            <button
              type="button"
              className="cg-send-btn"
              onClick={onStop}
              title="Stop generating"
            >
              <Square size={14} />
            </button>
          ) : (
            <button
              type="submit"
              className="cg-send-btn"
              disabled={!input.trim()}
              title="Send message"
            >
              <ArrowUp size={17} />
            </button>
          )}
        </form>
        <div className="cg-disclaimer">
          Grounded in crawled documents from https://smvdu.ac.in/ via ChromaDB &amp; Ollama.
        </div>
      </div>
    </>
  );
}
