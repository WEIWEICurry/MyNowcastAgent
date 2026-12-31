"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import {Access,request} from "./access";
import {Console,Navigation,useBoard} from "./console";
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

type Mode = "live" | "replay" | "beijing";
type Conversation = { renamed?: boolean; id: string; title: string; mode?: Mode };
type Turn = { id: string; question?: ChatEvent; steps: ChatEvent[]; answer?: ChatEvent };

const scenarios = [
  { name: "MS_DIMNet", frames: "5 帧观测 → 10 帧外推 · 每帧 6 分钟" },
  { name: "SARPolNet", frames: "10 帧观测 → 10 帧外推 · 每帧 6 分钟" },
];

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

function RadarMark({ className = "" }: { className?: string }) {
  return <span className={`radar-mark ${className}`} aria-hidden="true"><i /></span>;
}

function Welcome({ onSend, disabled }: { onSend: (text: string) => void; disabled: boolean }) {
  const [start,setStart] = useState("03:33");
  const [minutes,setMinutes] = useState(60);
  const [limit,setLimit] = useState(2);
  return <div className="welcome duty-home">
    <div className="home-intro">
      <small>北京　 /　BJXCN　 ·　2025.07.05</small>
      <h1>短临降水研判</h1>
      <p>选择起报时刻，研判未来一小时各区和高速沿线的雷达回波。</p>
    </div>
    <div className="home-options"><strong>选择外推模型</strong>
      <label>北京时间 <select value={start} onChange={e=>setStart(e.target.value)}>{Array.from({length:12},(_,i)=>{
        const t=213+i*6;const v="0"+Math.floor(t/60)+":"+String(t%60).padStart(2,"0");return <option key={v}>{v}</option>
      })}</select></label>
      <label>预报时段 <select value={minutes} onChange={e=>setMinutes(+e.target.value)}>{[18,30,60].map(x=><option key={x} value={x}>{x} 分钟</option>)}</select></label>
      <label>复核名额 <select value={limit} onChange={e=>setLimit(+e.target.value)}>{Array.from({length:9},(_,i)=><option key={i} value={i+1}>{i+1} 个</option>)}</select></label>
    </div>
    <div className="scenarios">{scenarios.map((scene,i)=><section key={scene.name}>
      <small className="model-type"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true"><path d="M2 8 12 3 22 8 12 13Z"/><path d="m2 12 10 5 10-5"/>{i===1&&<path d="m2 16 10 5 10-5"/>}</svg>{i?"双偏振外推":"单变量外推"}</small>
      <h2>{scene.name}</h2>
      <p>{i?"2 km 高度 · dBZ、KDP、ZDR → dBZ":"组合反射率 → 演示 dBZ"}</p>
      <p>{scene.frames}</p>
      <div><small>起报 {start}</small>
      <button className="scenario" disabled={disabled} onClick={()=>onSend("用 "+scene.name+" 从 "+start+" 开始北京值班，未来 "+minutes+" 分钟优先复核 "+limit+" 个区域。")}>开始演练　→</button></div>
    </section>)}</div>
    <footer>北京真实历史观测 · 冻结权重跨域演练，未经本地校准。输入“海淀区未来一小时会下雨吗？”可直接开始。</footer>
  </div>;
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

export default function Page() {
  return <Access>{(user,exit)=><Chat key={user} user={user} exit={exit}/>}</Access>;
}

function Chat({user,exit}:{user:string;exit:()=>void}) {
  const activeKey = "nowcast-active:"+user;
  const [page,openPage]=useState(0);
  const dashboard=useBoard(page);
  function go(n:number){
    openPage(n);setShowHistory(false);setSpeed(0);
    if(n===1)request<Conversation[]>("/api/conversations").then(setHistory).catch(e=>setError(e.message));
  }
  function openChat(id?:string){
    go(1);select(id);
  }
  const [session, setSession] = useState<string>();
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
    const controller=new AbortController();
    request<Conversation[]>("/api/conversations",{signal:controller.signal}).then(entries=>{
      if(controller.signal.aborted || submitLock.current || currentSession.current) return;
      const active = localStorage.getItem(activeKey);
      const stored = entries.find(e=>e.id===active && e.mode!=="live")?.id;
      setHistory(entries);
      currentSession.current=stored;
      setSession(stored);
    }).catch(()=>{if(!controller.signal.aborted)setError("无法读取历史对话，请刷新重试。")});
    return ()=>controller.abort();
  }, [activeKey]);

  useEffect(() => {
    if (!session || page!==1) return;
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
              return updated;
            });
          }
        }
      } catch (failure) {
        if (controller.signal.aborted || currentSession.current !== session) return;
        if ((failure as { status?: number }).status === 404) {
          setHistory((entries) => {
            const updated = entries.filter((entry) => entry.id !== session);
            return updated;
          });
          select(undefined);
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
  }, [session,page]);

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
  const archived = selected?.mode === "live";
  const latest = events.findLast((event) => event.kind === "assistant" && event.case_id);
  const busy = sending || Boolean(pending);
  const [speed,setSpeed] = useState(0);
  const bj = lastTurn?.answer?.duty?.beijing;
  useEffect(()=>{
    if (!speed || busy || draft) return;
    if (!bj || bj.last || error || lastTurn?.answer?.duty?.draft) {setSpeed(0);return;}
    const timer = setTimeout(()=>void send("推进一帧"+(bj.place?"，研判 "+bj.place:"")),speed*1000);
    return ()=>clearTimeout(timer);
  },[speed,busy,bj,session,error,draft]);

  function select(id: string | undefined) {
    setSpeed(0);
    if (currentSession.current !== id) {
      currentSession.current = id;
      cursor.current = 0;
      followScroll.current = true;
      retry.current = null;
      if (id) localStorage.setItem(activeKey, id);
      else localStorage.removeItem(activeKey);
      setSession(id);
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
      setHistory(updated);
      if (deleting && currentSession.current===id) select(undefined);
      dialog.current?.close();
    } catch (err) {
      setManageError(err instanceof Error ? err.message : "操作失败，请重试。");
    } finally {
      setSaving(false);
    }
  }

  async function send(value: string) {
    const text = value.trim();
    if (archived || !text || busy || submitLock.current) return;
    submitLock.current = true;
    setSending(true);
    setError("");
    try {
      let id = currentSession.current;
      if (!id) {
        id = (await request<{ conversation_id: string }>("/api/conversations", {
          method: "POST", body: JSON.stringify({ mode: "beijing" }),
        })).conversation_id;
        select(id);
        const entry: Conversation = { id, title: text, mode: "beijing" };
        setHistory((entries) => {
          const updated = [entry, ...entries];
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
        <div className="brand"><RadarMark /><div><strong>Nowcast</strong><span>交通防汛研判系统</span></div></div>
        <div className="nav-scroll">
        <Navigation page={page} go={go} admin={!!dashboard.board?.admin}/>
        {page===1&&<>
        <button className="new-chat" disabled={sending} onClick={() => select(undefined)}>
          <span aria-hidden="true">＋</span> 新建对话
        </button>
        {history.length > 0 && <nav className="history" aria-label="最近对话">
          <h2>最近对话</h2>
          {history.map((entry) => <div className="history-row" key={entry.id}>
            <button title={entry.title} className={entry.id === session ? "selected" : ""}
            aria-current={entry.id === session ? "page" : undefined} disabled={sending} onClick={() => select(entry.id)}>
            <span className="chat-icon" aria-hidden="true" /><span>{entry.title}</span>
            </button>
            <button className="manage-chat" title="重命名或删除" aria-label={"管理对话 "+entry.title}
              disabled={sending} onClick={()=>manage(entry)}>···</button>
          </div>)}
        </nav>}
        </>}</div>
        <div className="operator"><span>{user.slice(0,1).toUpperCase()}</span>
          <div><b>{user}</b><small>{dashboard.board?.admin?"管理员":"值班员"}</small></div>
          <button type="button" onClick={exit} aria-label="退出登录" title="退出登录">退出</button>
        </div>
      </aside>
      <dialog className="chat-dialog" ref={dialog} aria-labelledby="manage-title"
        onCancel={e=>{if(saving)e.preventDefault();}}>
        <form onSubmit={updateConversation}>
          <h2 id="manage-title">{deleting?"删除此对话？":"管理对话"}</h2>
          {deleting ? <>
            <strong>{editing?.title}</strong>
            <p>本地消息、研判与交班记录将一并删除，无法撤销。业务预报、风险记录和远端推理文件保留。</p>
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
      {page!==1?<Console page={page} go={go} menu={()=>setShowHistory(true)} chat={openChat} {...dashboard}/>:<main className="main">
        <header className="toolbar">
          <div className="toolbar-title">
            <button className="menu-toggle" aria-label="打开对话历史" aria-expanded={showHistory} onClick={() => setShowHistory(true)}>☰</button>
            <span>{selected?.title ?? "智能研判"}</span>
          </div>
          <div className="toolbar-context">
            {(bj||speed>0) && <select className="speed" value={speed} aria-label="模拟时钟" onChange={e=>setSpeed(+e.target.value)}>
              <option value={0}>手动推进</option><option value={6}>自动 · 间隔 6 秒</option><option value={30}>自动 · 间隔 30 秒</option>
            </select>}
            {bj?<strong>北京 {bj.times[0]}</strong>:latest && <span className="current-case">{latest.case_id} · 第 {latest.cutoff} 帧</span>}
            <span className="mode"><i /> {archived ? "只读历史" : "模拟值班"}</span>
          </div>
        </header>
        <div className="thread" ref={scroll} onScroll={(event) => {
          const node = event.currentTarget;
          followScroll.current = node.scrollHeight - node.scrollTop - node.clientHeight < 90;
        }}>
          {!archived && !turns.length && !pending && <Welcome disabled={busy} onSend={(text) => void send(text)} />}
          <div className={events.some(e=>e.duty)?"turns duty-turns":"turns"} role="log" aria-live="polite" aria-label="对话记录">
            {turns.map((turn) => <article className="turn" key={turn.id}>
              {turn.question && <div className="user-message">{turn.question.text}</div>}
              <div className="assistant">
                <RadarMark className="assistant-avatar" />
                <div className="assistant-content">
                  <h2 className="assistant-label">研判助手</h2>
                  <TaskDetails turn={turn} />
                  {turn.answer ? <Answer event={turn.answer} send={!archived && turn===lastTurn && !busy ? send : undefined} /> : !turn.steps.length &&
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
            {archived ? <p className="scope">此历史对话仅供查阅。<button type="button" onClick={()=>select(undefined)}>新建值班对话</button></p> : <>
            <form className="composer" onSubmit={submit}>
              <label htmlFor="message" className="sr-only">输入研判请求</label>
              <textarea id="message" value={draft} rows={2} maxLength={2000}
                placeholder={latest ? "问「刚才第二个怎么样了」或「生成交班稿」…" : "问「海淀区未来一小时会下雨吗」或「京藏高速沿线呢」…"}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    void send(draft);
                  }
                }} />
              <div className="composer-actions">
                <div className="quick-actions">
                    <button type="button" onClick={() => void send("未来半小时优先复核哪两个行政区？")} disabled={busy}>优先复核清单</button>
                    {bj&&<button type="button" onClick={()=>void send("哪些高速路段优先复核？")} disabled={busy}>高速路段</button>}
                    {!latest&&<button type="button" onClick={()=>void send("目前有哪些待办风险事件？")} disabled={busy}>查询待办</button>}
                    <button type="button" onClick={() => void send("有哪些可用个例？")} disabled={busy}>查看模拟时间</button>
                    {latest && <button type="button" onClick={() => void send("推进一帧")} disabled={busy}>推进一帧 <span aria-hidden="true">→</span></button>}
                </div>
                <button className="send" type="submit" disabled={busy || !draft.trim()} aria-label="发送消息">↑</button>
              </div>
            </form>
            <p className="scope">历史回放用于研究研判，预报时效相对于起报时刻。</p>
            </>}
          </div>
        </div>
      </main>}
    </div>
  );
}
