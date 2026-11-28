"use client";

import { FormEvent, useEffect, useRef, useState } from "react";

type ChatEvent = {
  id: number;
  turn_id: string;
  kind: "user" | "progress" | "assistant";
  text: string;
  case_id?: string;
  cutoff?: number;
  version?: string;
  risk_status?: string;
  elapsed_seconds?: number;
  failed?: boolean;
  llm?: boolean;
};

const scenarios = [
  { name: "单变量回波", detail: "KNMI · DiffCast–SimVP", note: "6 帧观测 → 12 帧外推", prompt: "开始回放 KNMI-001" },
  { name: "双偏振强回波", detail: "NJU-CPOL · Work2", note: "10 帧观测 → 10 帧外推", prompt: "用三变量外推 216 号事件" },
];

const conversationKey = "nowcast-conversation";

async function json<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...options?.headers },
    cache: "no-store",
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const detail = typeof payload.detail === "string" ? payload.detail : "本地服务暂时不可用，请重试。";
    throw Object.assign(new Error(detail), { status: response.status });
  }
  return response.json();
}

export default function Chat() {
  const [session, setSession] = useState<string>();
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [sent, setSent] = useState<string>();
  const [sending, setSending] = useState(false);
  const cursor = useRef(0);
  const submitLock = useRef(false);
  const retry = useRef<{ id: string; text: string } | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const stored = localStorage.getItem(conversationKey);
    if (stored) setSession(stored);
  }, []);

  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const packet = await json<{ events: ChatEvent[] }>(
          `/api/conversations/${session}/events?after=${cursor.current}`, { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const latest = packet.events.at(-1);
        if (latest) {
          cursor.current = latest.id;
          setEvents((earlier) => [...earlier, ...packet.events]);
        }
      } catch (failure) {
        if (controller.signal.aborted) return;
        if ((failure as { status?: number }).status === 404) {
          localStorage.removeItem(conversationKey);
          cursor.current = 0;
          setSession(undefined);
          setEvents([]);
          setSent(undefined);
          return;
        }
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 1200);
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [session]);

  useEffect(() => {
    const container = bottom.current?.parentElement;
    if (container && events.length) container.scrollTop = container.scrollHeight;
  }, [events.length]);

  const latest = events.findLast((event) => event.kind !== "progress");
  const pendingId = latest?.kind === "user" ? latest.turn_id
    : sent && !events.some((event) => event.turn_id === sent && event.kind === "assistant") ? sent : undefined;
  const pendingProgress = events.findLast((event) => event.turn_id === pendingId && event.kind === "progress");
  const current = events.findLast((event) => event.kind === "assistant" && event.case_id);
  const busy = sending || Boolean(pendingId);

  async function send(value: string) {
    const message = value.trim();
    if (!message || busy || submitLock.current) return;
    submitLock.current = true;
    setSending(true);
    setError("");
    try {
      let id = session;
      if (!id) {
        const created = await json<{ conversation_id: string }>("/api/conversations", { method: "POST" });
        id = created.conversation_id;
        localStorage.setItem(conversationKey, id);
        setSession(id);
      }
      if (retry.current?.text !== message) retry.current = { text: message, id: crypto.randomUUID() };
      const saved = await json<{ turn_id: string }>(`/api/conversations/${id}/messages`, {
        method: "POST",
        body: JSON.stringify({ text: message, client_message_id: retry.current.id }),
      });
      retry.current = null;
      setSent(saved.turn_id);
      setDraft("");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "消息提交失败，请重试。");
    } finally {
      submitLock.current = false;
      setSending(false);
    }
  }

  function newChat() {
    cursor.current = 0;
    retry.current = null;
    localStorage.removeItem(conversationKey);
    setSession(undefined);
    setEvents([]);
    setSent(undefined);
    setDraft("");
    setError("");
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send(draft);
  }

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand"><span className="radar-mark" aria-hidden="true" /><div>短临雷达研判</div></div>
        <div className="top-actions">
          <span className="mode"><i />历史回放</span>
          <button className="outline" onClick={newChat} disabled={busy || !events.length}>＋ 新对话</button>
        </div>
      </header>
      <main className="workspace">
        <aside className="rail" aria-label="回放场景">
          <h2>回放场景</h2>
          {scenarios.map((scene) => (
            <button className="scenario" key={scene.name} disabled={busy} onClick={() => void send(scene.prompt)}>
              <span className="scenario-title">{scene.name}<span aria-hidden="true">↗</span></span>
              <span className="mono">{scene.detail}</span>
              <span>{scene.note}</span>
            </button>
          ))}
          <div className="rail-current">
            <h2>当前观测</h2>
            {current
              ? <><strong>{current.case_id}</strong><span>最新起报 · 第 {current.cutoff} 帧</span></>
              : <span>等待选择个例</span>}
          </div>
        </aside>
        <section className="chat" aria-label="回波研判对话">
          <div className="chat-heading"><span className="status-dot" />研判对话</div>
          <div className="chat-scroll" role="log" aria-live="polite" aria-label="对话记录">
            {!events.length && !pendingId ? (
              <div className="intro">
                <span className="radar-mark intro-mark" aria-hidden="true" />
                <h1>从一次雷达回放开始</h1>
                <p>选择历史个例启动外推。推进观测后，可以追问回波变化、关注区和风险依据。</p>
                <div className="quick">
                  <button onClick={() => void send("有哪些可用个例？")} disabled={busy}>查看可用个例 <span>↗</span></button>
                  <button onClick={() => void send("两套模型有什么区别？")} disabled={busy}>了解两套模型 <span>↗</span></button>
                </div>
              </div>
            ) : null}
            {events.filter((event) => event.kind !== "progress").map((event) => (
              <article key={event.id} className={`message ${event.kind}`}>
                <div className="message-label">{event.kind === "user" ? "你" : "研判助手"}</div>
                <div className={`message-body${event.failed ? " failed" : ""}`}>{event.text}</div>
                {event.version && (
                  <div className="message-meta">
                    <span>{event.version}</span>
                    <span>远程 {event.elapsed_seconds?.toFixed(1)} 秒</span>
                    <span>{event.llm ? "大模型研判" : "规则摘要"}</span>
                    <span title={event.turn_id}>任务 {event.turn_id.slice(0, 8)}</span>
                  </div>
                )}
              </article>
            ))}
            {pendingId && <div className="progress" role="status"><i />{pendingProgress?.text ?? "正在理解请求…"}</div>}
            <div ref={bottom} />
          </div>
          <div className="composer-wrap">
            {current && <div className="followups">
              <button onClick={() => void send("推进一帧")} disabled={busy}>推进一帧 ↗</button>
              <button onClick={() => void send("为什么有这个风险提示？")} disabled={busy}>查看风险依据 ↗</button>
            </div>}
            {error && <p className="error" role="alert">{error}</p>}
            <form onSubmit={submit} className="composer">
              <label htmlFor="message" className="sr-only">输入研判请求</label>
              <textarea id="message" value={draft} rows={1} maxLength={2000}
                placeholder="输入个例或询问风险变化…"
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    void send(draft);
                  }
                }} />
              <button type="submit" disabled={busy || !draft.trim()} aria-label="发送消息">↑</button>
            </form>
            <p className="scope">历史回放按预报帧展示，用于研究研判。</p>
          </div>
        </section>
      </main>
    </div>
  );
}
