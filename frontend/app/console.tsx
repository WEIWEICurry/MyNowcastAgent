import {useCallback,useEffect,useRef,useState} from "react";
import {api,clock,pages,pending,type Board,type Job,type Nav} from "./operations";
import {Monitor} from "./monitor";
import {ForecastDesk} from "./forecast-desk";
import {Manage,Registry,Risks} from "./management";

const icons=[
  "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  "M4 4h16v13H9l-5 4zM8 9h8M8 13h5",
  "M20 9a9 9 0 1 1-5-5M12 12l9-9M16 12a4 4 0 1 1-4-4",
  "M6 15a4 4 0 1 1 1-8 6 6 0 0 1 11 2 3 3 0 0 1 0 6M9 14l-2 6M14 14l-2 6M19 14l-2 6",
  "M12 3 2 21h20zM12 9v5M12 17v1",
  "M3 6a9 3 0 1 0 18 0 9 3 0 1 0-18 0v12a9 3 0 1 0 18 0V6M3 12a9 3 0 1 0 18 0",
  "M3 5l6-2 6 2 6-2v16l-6 2-6-2-6 2zM9 3v16M15 5v16",
  "M3 12a9 9 0 1 0 2-6L3 9M3 4v5h5M12 7v5l4 2",
  "M3 7l9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5",
  "M12 12a4 4 0 1 0 0-8 4 4 0 1 0 0 8M4 21a8 7 0 0 1 16 0",
  "M5 3h14v18H5zM9 8h6M9 12h6M9 16h4"
];
export function Navigation({page,go,admin}:{page:number;go:(n:number)=>void;admin:boolean}){
  return <nav className="op-nav" aria-label="业务导航">{pages.map((p,i)=>i>8&&!admin?null:<div key={p}>
    {([2,5,8].includes(i))&&<small>{i===2?"预报业务":i===5?"数据中心":"系统管理"}</small>}
    <button aria-current={i===page?"page":undefined} onClick={()=>go(i)}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={icons[i]}/></svg>{p}</button>
  </div>)}</nav>
}

export function useBoard(page:number){
  const [board,set]=useState<Board>();
  const [error,fail]=useState("");
  const sequence=useRef(0);
  const refresh=useCallback(()=>{
    const n=++sequence.current;
    api<Board>("board").then(b=>{if(sequence.current===n){set(b);fail("")}}).catch(e=>{if(sequence.current===n)fail(e.message)});
  },[]);
  useEffect(()=>{refresh()},[page,refresh]);
  const running=board?.jobs.some(pending);
  useEffect(()=>{
    if(page===1)return;
    const timer=setInterval(refresh,running?3000:30000);
    return ()=>clearInterval(timer);
  },[running,page,refresh]);
  return {board,error,refresh};
}

export function Console({page,go,chat,menu,board,error,refresh}:Nav&ReturnType<typeof useBoard>&{page:number;menu:()=>void}){
  const [cut,setCut]=useState(10);
  const [ids,setIds]=useState<string[]>([]);
  const [date,setDate]=useState("2025-07-05");
  const [risk,select]=useState("");
  const [saving,setSaving]=useState(false);
  const [notice,show]=useState("");
  useEffect(()=>show(""),[page]);
  const screen=useRef<HTMLDivElement>(null);
  useEffect(()=>{screen.current?.scrollTo(0,0)},[page]);
  async function mutate(path:string,body:unknown){
    if(saving)return false;
    setSaving(true);show("");
    try{await api(path,body);refresh();show("操作已保存");return true}
    catch(e){show((e as Error).message);return false}
    finally{setSaving(false)}
  }
  function view(j:Job){setCut(j.cutoff);setIds([j.job]);go(3)}
  const edit={mutate,saving};
  const recent=board?.jobs.find(j=>j.status==="完成");
  return <main className="op-main">
    <header className="toolbar"><div className="toolbar-title"><button className="menu-toggle" aria-label="打开导航" onClick={menu}>☰</button>
      <span>{pages[page]}</span></div><div className="toolbar-context">
        {(page===0||page===3||page===4)&&<strong>2025-07-05　{page===0?recent?.issue??"03:33":page===3?clock(213+6*(cut-10)):""}</strong>}
        <span className="mode"><i/>北京历史演练</span></div></header>
    <div className="op-content" ref={screen}><div className="op-wrap">
      {error&&<p role="alert">{error} <button onClick={refresh}>重试</button></p>}
      {notice&&<button className="op-note" onClick={()=>show("")}>{notice}　×</button>}
      {!board&&!error&&<p>正在读取值班记录…</p>}
      {board&&<>
        {(page===0||page===3)&&<ForecastDesk key={page} board={board} home={!page} cut={cut} setCut={setCut} ids={ids} setIds={setIds} go={go} chat={chat} refresh={refresh} open={r=>{select(r.id);go(4)}}/>}
        {(page===2||page===5)&&<Monitor data={page===5} home={date} admin={board.admin} select={d=>{setDate(d);go(2)}} forecast={n=>{setCut(n);setIds([]);go(3)}}/>}
        {page===4&&<Risks board={board} selected={risk} open={select} view={view} {...edit}/>}
        {page===6&&<Registry board={board} {...edit}/>}
        {page>=7&&<Manage key={page} board={board} page={page} view={view} chat={chat} {...edit}/>}
      </>}
      <footer>历史演练 · 模型跨域未校准，风险提示仅用于内部复核。</footer>
    </div></div>
  </main>
}
