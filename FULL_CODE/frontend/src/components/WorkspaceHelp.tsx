import { Whale } from "./Tide";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowUp, ArrowUpRight, RotateCcw, X } from "lucide-react";
import { ApiError, apiRequest } from "../api/client";
import { findTopic, guideTopics } from "./guideTopics";
import "./workspace-help.css";

type Answer = {
  answer: string;
  sources: { id: string; title: string; excerpt: string }[];
  localTopic?: string;
  fallback?: boolean;
};

type GuideProps = {
  offline: boolean;
  destinations: { to: string; label: string }[];
  onNavigate: (path: string) => void;
};

function localAnswer(text: string): Answer {
  const topic = findTopic(text);
  return { sources: [], localTopic: topic?.id,
    answer: topic?.answer ?? "I can help with Lumera workflows. Choose a topic below or ask about risk, approvals, fairness or wearables." };
}

export function WorkspaceHelp({ offline, destinations, onNavigate }: GuideProps) {
  const [open, setOpen] = useState(false);
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<{ question: string; reply?: Answer; failed?: boolean }[]>([]);
  const [loading, setLoading] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const launcher = useRef<HTMLButtonElement>(null);
  const transcript = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open) input.current?.focus();
  }, [open]);

  useEffect(() => {
    const area = transcript.current;
    if (area) area.scrollTop = area.scrollHeight;
  }, [messages, open, loading]);

  function close() {
    setOpen(false);
    launcher.current?.focus();
  }

  async function ask(value: string) {
    const text = value.trim();
    if (loading || !text) return;
    input.current?.focus();
    setQuestion("");
    setLoading(true);
    setMessages(history => [...history, { question: text }]);
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 9000);
    try {
      const topic = findTopic(text);
      const query = text.length < 3 ? topic?.question : text;
      let reply = offline || !query ? localAnswer(text) : await apiRequest<Answer>("/api/v1/help/chat", {
        method: "POST", body: JSON.stringify({ question: query }), signal: controller.signal,
      });
      if (!reply.sources.length && topic) reply = localAnswer(text);
      setMessages(history => [...history.slice(0, -1), { question: text, reply }]);
    } catch (error) {
      const unavailable = error instanceof ApiError && (error.status === 0 || error.status >= 500);
      const reply = unavailable ? { ...localAnswer(text), fallback: true } : undefined;
      setMessages(history => [...history.slice(0, -1), { question: text, reply, failed: true }]);
    } finally {
      window.clearTimeout(timeout);
      setLoading(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void ask(question);
  }

  const last = messages.at(-1)?.reply;
  const topicId = last?.localTopic ?? last?.sources[0]?.id;
  const destination = destinations.find(item => item.to === guideTopics.find(topic => topic.id === topicId)?.to);
  return (
    <div className="workspace-help">
      {open && (
        <section id="workspace-help-panel" className="workspace-help-panel" role="dialog"
          aria-labelledby="workspace-help-title" onKeyDown={event => { if (event.key === "Escape") close(); }}>
          <header>
            <Whale />
            <div><h2 id="workspace-help-title">Lumera guide</h2><p>{offline ? "Offline help" : "Workspace help"} · Leave out patient details.</p></div>
            {!!messages.length && <button type="button" aria-label="Clear conversation" disabled={loading}
              onClick={() => { setMessages([]); input.current?.focus(); }}><RotateCcw size={16}/></button>}
            <button type="button" className="btn" aria-label="Close Lumera guide" onClick={close}><X size={17} /></button>
          </header>
          <div className="workspace-help-transcript" ref={transcript} role="log" aria-label="Conversation">
            {!messages.length && <h3>What would you like to do?</h3>}
            {messages.map(({ question: text, reply, failed }, index) => (
              <div key={index} className="workspace-help-exchange">
                <p className="workspace-help-question">{text}</p>
                {failed && <p role="alert">{reply?.fallback ? "Live guide unavailable. Showing offline help." : "Couldn’t load this answer."}
                  <button type="button" disabled={loading} onClick={() => void ask(text)}>Retry</button></p>}
                {reply && <>
                  <p className="workspace-help-answer">{reply.answer}</p>
                  {reply.sources.map(source => <details key={source.id}>
                    <summary>{source.title}</summary><p>{source.excerpt}</p>
                  </details>)}
                </>}
              </div>
            ))}
            {loading && <p className="workspace-help-loading">Looking in the guide…</p>}
            {!loading && destination && !offline && <button type="button" className="guide-link"
              onClick={() => { close(); onNavigate(destination.to); }}>Open {destination.label} <ArrowUpRight size={15}/></button>}
            {!loading && !topicId && <div className="workspace-help-starters">
              {guideTopics.slice(0, 4).map(({ question: text }) => <button key={text} type="button"
                onClick={() => void ask(text)}>{text}<ArrowUpRight size={16}/></button>)}
            </div>}
          </div>
          <form onSubmit={submit}>
            <input ref={input} className="input" aria-label="Ask a question" placeholder="Ask about Lumera" value={question}
              maxLength={500} onChange={event => setQuestion(event.target.value)} />
            <button type="submit" className="btn btn-primary" aria-label="Send question" disabled={loading || !question.trim()}>
              <ArrowUp size={18} />
            </button>
          </form>
        </section>
      )}
      <button ref={launcher} type="button" className="workspace-help-toggle" aria-label="Lumera guide" aria-expanded={open}
        aria-controls={open ? "workspace-help-panel" : undefined} onClick={() => open ? close() : setOpen(true)}>
        <Whale /> <span>Lumera guide</span>
      </button>
    </div>
  );
}
