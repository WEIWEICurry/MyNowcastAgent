"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import DutyCard, { type Duty } from "./duty-card";
import ForecastCard, { type StructuredForecast } from "./forecast-card";
import WeatherCard, { type WeatherResult } from "./weather-card";

type ChatEvent = {
  id: number;
  turn_id: string;
  kind: "user" | "progress" | "assistant";
  text: string;
  status?: string;
  case_id?: string;
  cutoff?: number;
  version?: string;
  risk_status?: string;
  elapsed_seconds?: number;
  failed?: boolean;
  llm?: boolean;
  duty?: Duty;
  handover?: string;
  forecast?: StructuredForecast;
  weather?: WeatherResult;
};

type Mode = "live" | "replay";
type Conversation = { renamed?: boolean; id: string; title: string; mode?: Mode };
type Turn = { id: string; question?: ChatEvent; steps: ChatEvent[]; answer?: ChatEvent };

const scenarios = [
  { name: "MS_DIMNet", model: "RadarCIKM · 单变量相对高回波跟踪", frames: "5 帧观测 → 10 帧外推 · 每帧 6 分钟" },
  { name: "SARPolNet", model: "NJU-CPOL · 双偏振强回波监测", frames: "10 帧观测 → 10 帧外推 · 每帧 6 分钟" },
];
const weatherScenarios = [
  { name: "比较出发时间", model: "现在走还是等半小时", frames: "按同样的出行时长比较", prompt: "南京，户外活动 20 分钟，现在出发还是等 30 分钟？" },
  { name: "查询逐小时天气", model: "气温、风和降水", frames: "按地点和时间查询", prompt: "南京明天几点最热？" },
];
const activeKey = "nowcast-conversation";
const historyKey = "nowcast-conversation-history";
const untitled = "雷达回放对话";

function turnGroups(events: ChatEvent[]): Turn[] {
  const turns = new Map<string, Turn>();
  for (const event of events) {
    const turn = turns.get(event.turn_id) ?? { id: event.turn_id, steps: [] };
    if (event.kind === "user") turn.question = event;
    if (event.kind === "progress") turn.steps.push(event);
    if (event.kind === "assistant") turn.answer = event;
    turns.set(event.turn_id, turn);
  }
  return [...turns.values()];
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...options?.headers },
    cache: "no-store",
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const message = typeof payload?.detail === "string" ? payload.detail : "本地服务暂时不可用，请重试。";
    throw Object.assign(new Error(message), { status: response.status });
  }
  return response.json();
}

function readHistory(): Conversation[] {
  try {
    const rows: unknown = JSON.parse(localStorage.getItem(historyKey) ?? "[]");
    return Array.isArray(rows) ? rows.filter((row) => typeof row?.id === "string" && typeof row?.title === "string") : [];
  } catch {
    return [];
  }
}

function RadarMark({ className = "" }: { className?: string }) {
  return <span className={`radar-mark ${className}`} aria-hidden="true"><i /></span>;
}

function Welcome({ onSend, disabled, mode }: { onSend: (text: string) => void; disabled: boolean; mode: Mode }) {
  const [cases,setCases] = useState(["CIKM-001","NJU-216-000"]);
  const [minutes,setMinutes] = useState(30);
  const [limit,setLimit] = useState(2);
  if (mode==="replay") return <div className="welcome duty-home">
    <div className="home-intro">
      <small>交通防汛　 /　历史雷达演练</small>
      <h1>短临降水研判工作台</h1>
      <p>选择一次降水过程，确定优先复核区域。新观测到达后，再检查上一轮判断。</p>
      <div className="radar-figure" aria-hidden="true"><span className="radar-orbit"/><span className="radar-sweep"/><i className="echo echo-one"/><i className="echo echo-two"/></div>
    </div>
    <div className="home-options"><strong>布置值班任务</strong>
      <label>预报时段 <select value={minutes} onChange={e=>setMinutes(+e.target.value)}>{[18,30,60].map(x=><option key={x} value={x}>{x} 分钟</option>)}</select></label>
      <label>复核名额 <select value={limit} onChange={e=>setLimit(+e.target.value)}>{Array.from({length:9},(_,i)=><option key={i} value={i+1}>{i+1} 个</option>)}</select></label>
    </div>
    <div className="scenarios">{scenarios.map((scene,i)=><section key={scene.name}>
      <small>{scene.model}</small>
      <h2>{scene.name}</h2>
      <p>{i?"dBZ、KDP、ZDR → dBZ":"单通道反射率 → 归一化回波"}</p>
      <p>{scene.frames}</p>
      <div><select aria-label={scene.name+" 个例"} value={cases[i]} onChange={e=>setCases(cases.map((c,j)=>i===j?e.target.value:c))}>
        {(i?["NJU-216-000","NJU-217-000","NJU-218-000"]:["CIKM-001","CIKM-002","CIKM-003"]).map(c=><option key={c}>{c}</option>)}
      </select>
      <button className="scenario" disabled={disabled} onClick={()=>onSend("用 "+cases[i]+" 开始值班，未来 "+minutes+" 分钟优先复核 "+limit+" 个区域。")}>开始演练　→</button></div>
    </section>)}</div>
    <footer>模拟责任区采用 3 × 3 雷达网格，研判结果仅供历史复核。</footer>
  </div>;
  return (
    <div className="welcome">
      <div className="welcome-main">
        <div className="welcome-copy">
          <h1>天气与出行</h1>
          <p>查逐小时天气，或比较未来一小时的出发窗口。</p>
        </div>
        <div className="radar-figure" aria-hidden="true">
          <span className="radar-orbit" /><span className="radar-sweep" />
          <i className="echo echo-one" /><i className="echo echo-two" /><i className="echo echo-three" />
        </div>
      </div>
      <div className="scenarios">
        {weatherScenarios.map((scene, index) => (
          <button className="scenario" key={scene.name} disabled={disabled} onClick={() => onSend(scene.prompt)}>
            <span className={`scenario-icon scenario-icon-${index}`} aria-hidden="true"><i /></span>
            <span className="scenario-copy">
              <strong>{scene.name}</strong>
              <span>{scene.model}</span>
              <small>{scene.frames}</small>
            </span>
            <span className="scenario-arrow" aria-hidden="true">↗</span>
          </button>
        ))}
      </div>
    </div>
  );
}

function TaskDetails({ turn }: { turn: Turn }) {
  const latest = turn.steps.at(-1);
  if (!latest) return null;
  const failed = turn.answer?.failed;
  const completed = Boolean(turn.answer);
  const label = failed ? "推理未完成"
    : completed ? "推理完成"
    : latest.status === "running" ? "GPU 正在推理"
    : latest.status === "queued" ? "等待 GPU"
    : latest.status === "reconnecting" ? "正在恢复连接"
    : "准备推理";

  return (
    <details className="task">
      <summary>
        <span className={`signal ${completed ? (failed ? "failed" : "success") : "running"}`} />
        <strong>{label}</strong>
        <span className="task-context">{latest.case_id}{latest.cutoff ? ` · 第 ${latest.cutoff} 帧起报` : ""}</span>
        {turn.answer?.elapsed_seconds !== undefined &&
          <span className="task-timing">{turn.answer.elapsed_seconds.toFixed(1)} 秒</span>}
        <span className="chevron" aria-hidden="true" />
      </summary>
      <div className="task-detail">
        <ol>{turn.steps.map((step) => <li key={step.id}>{step.text}</li>)}</ol>
        <dl><dt>任务编号</dt><dd>{turn.id}</dd></dl>
      </div>
    </details>
  );
}

function Answer({ event, send }: { event: ChatEvent; send?:(s:string)=>void }) {
  if (event.duty) return <DutyCard data={event.duty} text={event.text} send={send} />;
  if (event.handover) return <div className="duty-draft">{event.text}</div>;
  if (event.weather) return <WeatherCard data={event.weather} />;
  if (event.forecast) return <ForecastCard data={event.forecast} llm={event.llm} />;
  const blocks = event.text.split(/\n\s*\n/);
  if (!event.version) return <div className={event.failed ? "answer-copy answer-failed" : "answer-copy"}>
    {blocks.map((block, index) => <p key={index}>{block}</p>)}
  </div>;

  return (
    <div className="forecast">
      <div className="forecast-head">
        <h2>{blocks[0].split(" · ")[0]}</h2>
        {event.risk_status && <span className={`risk ${["首次触发", "持续关注"].includes(event.risk_status) ? "risk-active" : ""}`}>{event.risk_status}</span>}
      </div>
      <div className="forecast-meta">{event.case_id} · 第 {event.cutoff} 帧起报</div>
      <div className="answer-copy">
        {blocks.slice(1).map((block, index) => <p key={index}>{block}</p>)}
      </div>
      <div className="forecast-foot"><span>{event.version}</span><span>{event.llm ? "大模型研判" : "规则摘要"}</span></div>
    </div>
  );
}

export default function Chat() {
  const [session, setSession] = useState<string>();
  const [mode, setMode] = useState<Mode>("replay");
  const dialog = useRef<HTMLDialogElement>(null);
  const [editing,setEditing] = useState<Conversation>();
  const [title,setTitle] = useState("");
  const [deleting,setDeleting] = useState(false);
  const [saving,setSaving] = useState(false);
  const [manageError,setManageError] = useState("");
  const [history, setHistory] = useState<Conversation[]>([]);
  const [events, setEvents] = useState<ChatEvent[]>([]);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [pollWarning, setPollWarning] = useState(false);
  const [sent, setSent] = useState<string>();
  const [sending, setSending] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const currentSession = useRef<string | undefined>(undefined);
  const cursor = useRef(0);
  const submitLock = useRef(false);
  const retry = useRef<{ id: string; text: string } | null>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const followScroll = useRef(true);

  useEffect(() => {
    const stored = localStorage.getItem(activeKey) ?? undefined;
    const entries = readHistory();
    setHistory(stored && !entries.some((entry) => entry.id === stored) ? [{ id: stored, title: untitled }, ...entries] : entries);
    currentSession.current = stored;
    if (stored) setMode(entries.find((entry) => entry.id === stored)?.mode ?? "replay");
    setSession(stored);
  }, []);

  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const packet = await request<{ events: ChatEvent[]; title?: string }>(
          `/api/conversations/${session}/events?after=${cursor.current}`, { signal: controller.signal },
        );
        if (controller.signal.aborted || currentSession.current !== session) return;
        setPollWarning(false);
        const latest = packet.events.at(-1);
        if (packet.title) {
          const saved = packet.title;
          setHistory(entries => entries.map(e => e.id===session ? {...e,title:saved,renamed:true} : e));
        }
        if (latest) {
          cursor.current = latest.id;
          setEvents((earlier) => [...earlier, ...packet.events]);
          const firstPrompt = packet.events.find((event) => event.kind === "user");
          if (firstPrompt) {
            setHistory((entries) => {
              const updated = entries.map((entry) => entry.id === session && !entry.renamed && entry.title === untitled
                ? { ...entry, title: firstPrompt.text } : entry);
              localStorage.setItem(historyKey, JSON.stringify(updated));
              return updated;
            });
          }
        }
      } catch (failure) {
        if (controller.signal.aborted || currentSession.current !== session) return;
        if ((failure as { status?: number }).status === 404) {
          setHistory((entries) => {
            const updated = entries.filter((entry) => entry.id !== session);
            localStorage.setItem(historyKey, JSON.stringify(updated));
            return updated;
          });
          select(undefined, mode);
          return;
        }
        setPollWarning(true);
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 1200);
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [session, mode]);

  useEffect(() => {
    const container = scroll.current;
    if (!container || !followScroll.current) return;
    const answer = events.at(-1);
    const report = (answer?.duty || answer?.forecast || answer?.weather) && container.querySelector(".turn:last-child .forecast-report");
    if (report) {
      container.scrollTop += report.getBoundingClientRect().top - container.getBoundingClientRect().top - 12;
    } else {
      container.scrollTop = container.scrollHeight;
    }
  }, [events, sent]);

  const turns = turnGroups(events);
  const lastTurn = turns.at(-1);
  const pending = lastTurn?.question && !lastTurn.answer ? lastTurn
    : sent && !turns.some((turn) => turn.id === sent && turn.answer) ? { id: sent, steps: [] } : undefined;
  const selected = history.find((entry) => entry.id === session);
  const latest = events.findLast((event) => event.kind === "assistant" && event.case_id);
  const busy = sending || Boolean(pending);

  function select(id: string | undefined, nextMode: Mode) {
    if (currentSession.current !== id || mode !== nextMode) {
      currentSession.current = id;
      cursor.current = 0;
      followScroll.current = true;
      retry.current = null;
      if (id) localStorage.setItem(activeKey, id);
      else localStorage.removeItem(activeKey);
      setSession(id);
      setMode(nextMode);
      setEvents([]);
      setSent(undefined);
      setDraft("");
      setError("");
      setPollWarning(false);
    }
    setShowHistory(false);
  }

  function manage(entry:Conversation) {
    setEditing(entry);
    setTitle(entry.title.slice(0,80));
    setDeleting(false);
    setManageError("");
    dialog.current?.showModal();
  }

  async function updateConversation(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing || saving || (!deleting && !title.trim())) return;
    const id = editing.id;
    setSaving(true);
    setManageError("");
    try {
      await request("/api/conversations/"+id, deleting
        ? {method:"DELETE"}
        : {method:"PATCH",body:JSON.stringify({title:title.trim()})});
      const updated = deleting ? history.filter(e=>e.id!==id)
        : history.map(e=>e.id===id ? {...e,title:title.trim(),renamed:true} : e);
      localStorage.setItem(historyKey, JSON.stringify(updated));
      setHistory(updated);
      if (deleting && currentSession.current===id) select(undefined,mode);
      dialog.current?.close();
    } catch (err) {
      setManageError(err instanceof Error ? err.message : "操作失败，请重试。");
    } finally {
      setSaving(false);
    }
  }

  async function send(value: string) {
    const text = value.trim();
    if (!text || busy || submitLock.current) return;
    submitLock.current = true;
    setSending(true);
    setError("");
    try {
      let id = currentSession.current;
      if (!id) {
        id = (await request<{ conversation_id: string }>("/api/conversations", {
          method: "POST", body: JSON.stringify({ mode }),
        })).conversation_id;
        select(id, mode);
        const entry = { id, title: text, mode };
        setHistory((entries) => {
          const updated = [entry, ...entries].slice(0, 30);
          localStorage.setItem(historyKey, JSON.stringify(updated));
          return updated;
        });
      }
      if (retry.current?.text !== text) retry.current = { text, id: crypto.randomUUID() };
      const result = await request<{ turn_id: string }>(`/api/conversations/${id}/messages`, {
        method: "POST", body: JSON.stringify({ text, client_message_id: retry.current.id }),
      });
      retry.current = null;
      followScroll.current = true;
      setSent(result.turn_id);
      setDraft("");
    } catch (failure) {
      setDraft(text);
      setError(failure instanceof Error ? failure.message : "发送失败，请重试。");
    } finally {
      submitLock.current = false;
      setSending(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send(draft);
  }

  return (
    <div className="application">
      {showHistory && <button className="scrim" aria-label="关闭对话历史" onClick={() => setShowHistory(false)} />}
      <aside className={`sidebar ${showHistory ? "sidebar-open" : ""}`} aria-label="对话历史">
        <div className="brand"><RadarMark /><div><strong>Nowcast</strong><span>交通防汛演练</span></div></div>
        <button className="new-chat" disabled={sending} onClick={() => select(undefined, mode)}>
          <span aria-hidden="true">＋</span> 新建对话
        </button>
        <nav className="mode-switch" aria-label="对话模式">
          <button type="button" aria-pressed={mode === "replay"} disabled={sending} onClick={() => mode !== "replay" && select(undefined, "replay")}>防汛值班</button>
          <button type="button" aria-pressed={mode === "live"} disabled={sending} onClick={() => mode !== "live" && select(undefined, "live")}>公共天气</button>
        </nav>
        {history.length > 0 && <nav className="history" aria-label="最近对话">
          <h2>最近对话</h2>
          {history.map((entry) => <div className="history-row" key={entry.id}>
            <button title={entry.title} className={entry.id === session ? "selected" : ""}
            aria-current={entry.id === session ? "page" : undefined} disabled={sending} onClick={() => select(entry.id, entry.mode ?? "replay")}>
            <span className="chat-icon" aria-hidden="true" /><span>{entry.title}</span>
            </button>
            <button className="manage-chat" title="重命名或删除" aria-label={"管理对话 "+entry.title}
              disabled={sending} onClick={()=>manage(entry)}>···</button>
          </div>)}
        </nav>}
      </aside>
      <dialog className="chat-dialog" ref={dialog} aria-labelledby="manage-title"
        onCancel={e=>{if(saving)e.preventDefault();}}>
        <form onSubmit={updateConversation}>
          <h2 id="manage-title">{deleting?"删除此对话？":"管理对话"}</h2>
          {deleting ? <>
            <strong>{editing?.title}</strong>
            <p>本地消息、研判与交班记录将一并删除，无法撤销。远端推理文件保留。</p>
          </> : <label>对话名称
            <input autoFocus value={title} onFocus={e=>e.target.select()} onChange={e=>setTitle(e.target.value)}
              maxLength={80} required disabled={saving}/>
          </label>}
          {manageError && <p role="alert">{manageError}</p>}
          <div>
            {!deleting && <button className="remove" type="button" disabled={saving}
              onClick={()=>{setDeleting(true);setManageError("");}}>删除对话</button>}
            <button type="button" disabled={saving} onClick={()=>dialog.current?.close()}>取消</button>
            <button type="submit" disabled={saving || (!deleting && !title.trim())}
              className={deleting?"danger":"save"}>{saving?"处理中…":deleting?"确认删除":"保存名称"}</button>
          </div>
        </form>
      </dialog>
      <main className="main">
        <header className="toolbar">
          <div className="toolbar-title">
            <button className="menu-toggle" aria-label="打开对话历史" aria-expanded={showHistory} onClick={() => setShowHistory(true)}>☰</button>
            <span>{selected?.title ?? "新对话"}</span>
          </div>
          <div className="toolbar-context">
            {latest && <span className="current-case">{latest.case_id} · 第 {latest.cutoff} 帧</span>}
            <span className="mode"><i /> {mode === "live" ? "公共天气" : "模拟值班"}</span>
          </div>
        </header>
        <div className="thread" ref={scroll} onScroll={(event) => {
          const node = event.currentTarget;
          followScroll.current = node.scrollHeight - node.scrollTop - node.clientHeight < 90;
        }}>
          {!turns.length && !pending && <Welcome mode={mode} disabled={busy} onSend={(text) => void send(text)} />}
          <div className={events.some(e=>e.duty)?"turns duty-turns":"turns"} role="log" aria-live="polite" aria-label="对话记录">
            {turns.map((turn) => <article className="turn" key={turn.id}>
              {turn.question && <div className="user-message">{turn.question.text}</div>}
              <div className="assistant">
                <RadarMark className="assistant-avatar" />
                <div className="assistant-content">
                  <h2 className="assistant-label">研判助手</h2>
                  <TaskDetails turn={turn} />
                  {turn.answer ? <Answer event={turn.answer} send={turn===lastTurn && !busy ? send : undefined} /> : !turn.steps.length &&
                    <div className="reading" role="status"><span className="signal running" /> 正在理解请求</div>}
                </div>
              </div>
            </article>)}
            {pending && !turns.some((turn) => turn.id === pending.id) &&
              <div className="reading pending-message" role="status"><span className="signal running" /> 正在提交消息</div>}
          </div>
        </div>
        <div className="composer-area">
          <div className="composer-inner">
            {pollWarning && <p className="notice" role="status">与本地服务的连接暂时中断，正在重试。</p>}
            {error && <p className="notice error" role="alert">{error}</p>}
            <form className="composer" onSubmit={submit}>
              <label htmlFor="message" className="sr-only">输入研判请求</label>
              <textarea id="message" value={draft} rows={2} maxLength={2000}
                placeholder={mode === "live" ? "输入地点和想查的天气，或比较两个出发时段…" :
                  latest ? "问「刚才第二个怎么样了」或「生成交班稿」…" : "选择一个个例，或问未来一小时的回波会怎么变…"}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    void send(draft);
                  }
                }} />
              <div className="composer-actions">
                <div className="quick-actions">
                  {mode === "live" && <button type="button" onClick={() => void send("未来一小时可能有降雨吗？")} disabled={busy}>未来一小时会下雨吗？</button>}
                  {mode === "replay" && <>
                    <button type="button" onClick={() => void send("未来半小时优先复核哪两个区域？")} disabled={busy}>优先复核清单</button>
                    <button type="button" onClick={() => void send("有哪些可用个例？")} disabled={busy}>查看可用个例</button>
                    {latest && <button type="button" onClick={() => void send("推进一帧")} disabled={busy}>推进一帧 <span aria-hidden="true">→</span></button>}
                  </>}
                </div>
                <button className="send" type="submit" disabled={busy || !draft.trim()} aria-label="发送消息">↑</button>
              </div>
            </form>
            <p className="scope">{mode === "live" ? "按查询地点显示预报和出行时段依据。" : "历史回放用于研究研判，预报时效相对于起报时刻。"}</p>
          </div>
        </div>
      </main>
    </div>
  );
}
