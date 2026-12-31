"use client";

import { FormEvent, ReactNode, useEffect, useState } from "react";

type Session = {username: string|null; setup:boolean};

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...options,
    headers: {"Content-Type":"application/json","X-Nowcast":"workbench",...options?.headers},
    cache:"no-store",
  });
  if (!response.ok) {
    if (response.status===401 && !path.startsWith("/api/auth/")) window.dispatchEvent(new Event("expired"));
    const payload = await response.json().catch(()=>null);
    const message = typeof payload?.detail==="string"?payload.detail:"本地服务暂时不可用，请重试。";
    throw Object.assign(new Error(message), {status:response.status});
  }
  return response.json();
}

function legacyIds():string[] {
  try {
    const history = JSON.parse(localStorage.getItem("nowcast-conversation-history")??"[]");
    return history.map((row:{id:string})=>row?.id).filter((id:string)=>/^[a-f0-9]{32}$/i.test(id));
  } catch {return []}
}

export function Access({children}:{children:(name:string,exit:()=>void)=>ReactNode}) {
  const [session,setSession]=useState<Session>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [visible,show]=useState(false);
  const setup=session?.setup;
  const [legacy,setLegacy]=useState<string[]>([]);
  function check() {
    setError("");
    request<Session>("/api/auth/session").then(setSession).catch(()=>setError("无法连接值班服务，请确认后端已启动。"));
  }
  useEffect(()=>{
    setLegacy(legacyIds());
    check();
    function expired(){setSession({username:null,setup:false});setError("登录已过期，请重新登录。")}
    function sync(e:StorageEvent){if(e.key==="nowcast-auth-change") location.reload()}
    window.addEventListener("expired",expired);
    window.addEventListener("storage",sync);
    return ()=>{window.removeEventListener("expired",expired);window.removeEventListener("storage",sync)};
  },[]);
  useEffect(()=>{
    if(!session?.username)return;
    const timer=setInterval(()=>request<Session>("/api/auth/session").then(next=>{
      if(next.username!==session.username)setSession(next);
    }).catch(()=>{}),60000);
    return ()=>clearInterval(timer);
  },[session]);

  async function submit(event?:FormEvent<HTMLFormElement>){
    event?.preventDefault();
    if(busy)return;
    const values=event?new FormData(event.currentTarget):null;
    if(setup && values?.get("password")!==values?.get("confirm")){
      setError("两次输入的密码不一致。");return;
    }
    setBusy(true);setError("");
    try {
      const next=await request<Session>("/api/auth/"+(!values?"logout":setup?"setup":"login"),{
        method:"POST",body:values?JSON.stringify({
          username:values.get("username"),password:values.get("password"),legacy:setup?legacy:undefined,
        }):undefined,
      });
      if(setup){
        localStorage.removeItem("nowcast-conversation-history");
        localStorage.removeItem("nowcast-conversation");
      }
      show(false);setSession(next);
      localStorage.setItem("nowcast-auth-change",String(Date.now()));
    }catch(e){setError((e as Error).message)}finally{setBusy(false)}
  }
  if(session?.username)return <>{children(session.username,()=>void submit())}
    {error&&<button className="access-alert" onClick={()=>setError("")}>{error}</button>}</>;
  return <main className="gateway">
    <section className="atlas">
      <div className="wordmark"><span className="radar-mark"><i/></span> Nowcast</div>
      <div className="atlas-art" aria-hidden="true"/>
      <div className="atlas-copy"><div className="eyebrow">BEIJING　/　BJXCN</div>
        <h1>交通防汛<br/>短临降水研判系统</h1>
        <p>雷达回波外推　·　路段复核　·　值班交接</p>
      </div>
    </section>
    <section className="gate-panel">
      <form onSubmit={submit}>
        <div className="eyebrow">NOWCAST　/　北京值班工作台</div>
        <h2>{!session?"连接值班服务":setup?"创建值班账号":"值班登录"}</h2>
        {session&&<>
          <p>{setup?"首次使用，请设置本机的首个账号和密码。":"登录后继续查看雷达预报与交班记录。"}</p>
          <label>账号<input name="username" autoComplete="username" placeholder="输入值班账号" required minLength={2} maxLength={32}/></label>
          <label>密码<span className="pass-field">
            <input name="password" type={visible?"text":"password"} autoComplete={setup?"new-password":"current-password"} required minLength={10} maxLength={128} placeholder={setup?"至少 10 个字符":"输入密码"}/>
            <button type="button" onClick={()=>show(!visible)}>{visible?"隐藏":"显示"}</button>
          </span></label>
          {setup&&<label>确认密码<input name="confirm" type={visible?"text":"password"} required autoComplete="new-password" placeholder="再次输入密码"/></label>}
        </>}
        {setup&&<small>仅接入此浏览器侧栏仍保留的对话（{legacy.length} 条）。</small>}
        {error&&<p role="alert">{error}</p>}
        {session?<button className="enter" disabled={busy}>{busy?"正在处理…":setup?"创建并进入工作台":"登录工作台"} <span>→</span></button>
          :error&&<button className="enter" type="button" onClick={check}>重新连接</button>}
        <small>历史雷达演练系统 · 仅供研究使用</small>
      </form>
    </section>
  </main>;
}
