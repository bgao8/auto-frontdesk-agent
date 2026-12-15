import { useEffect, useRef, useState, type FormEvent } from "react";
import { sendMessage } from "./api";

interface Message {
  id: string;
  from: "customer" | "agent";
  text: string;
  failed?: boolean;
}

const SUGGESTIONS = [
  "How much is an oil change?",
  "My brakes grind when I stop",
  "My check engine light is on",
];

/** The agent sometimes writes **bold**; everything else is shown as plain text. */
function withBold(text: string) {
  return text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}

export default function Chat({ visible }: { visible: boolean }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [waiting, setWaiting] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!visible) return;
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [messages, waiting, visible]);

  async function deliver(id: string, text: string) {
    setWaiting(true);
    setMessages((all) => all.map((m) => (m.id === id ? { ...m, failed: false } : m)));
    try {
      const reply = await sendMessage(text, id);
      setMessages((all) => [...all, { id: crypto.randomUUID(), from: "agent", text: reply }]);
    } catch {
      setMessages((all) => all.map((m) => (m.id === id ? { ...m, failed: true } : m)));
    } finally {
      setWaiting(false);
    }
  }

  function send(raw: string) {
    const text = raw.trim();
    if (!text || waiting) return;
    const id = crypto.randomUUID();
    setMessages((all) => [...all, { id, from: "customer", text }]);
    setDraft("");
    inputRef.current?.focus();
    void deliver(id, text);
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    send(draft);
  }

  return (
    <section className="chat" hidden={!visible} aria-label="Chat">
      <div className="messages" ref={listRef} role="log">
        {messages.length === 0 && (
          <div className="chat-empty">
            <h2>What's going on with your car?</h2>
            <p>Ask about a price, a part, or a problem you've noticed.</p>
            <div className="suggestions">
              {SUGGESTIONS.map((s) => (
                <button key={s} type="button" onClick={() => send(s)}>{s}</button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={`message ${m.from}`}>
            <p>{m.from === "agent" ? withBold(m.text) : m.text}</p>
            {m.failed && (
              <div className="send-error">
                Couldn't get a reply.{" "}
                <button type="button" disabled={waiting} onClick={() => void deliver(m.id, m.text)}>
                  Try again
                </button>
              </div>
            )}
          </div>
        ))}
        {waiting && (
          <div className="message agent">
            <p className="typing" aria-label="Front desk is typing"><i /><i /><i /></p>
          </div>
        )}
      </div>
      <form className="composer" onSubmit={onSubmit}>
        <input
          ref={inputRef}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Type a message"
          aria-label="Message"
          autoComplete="off"
          autoFocus
        />
        <button type="submit" disabled={waiting || !draft.trim()}>Send</button>
      </form>
    </section>
  );
}
