import {useEffect,useState} from "react";
import {api,kind,levels,pct,stamp,states,type Board,type Edit,type Job,type Log,type Risk,type Rule} from "./operations";
import {RiskList} from "./forecast-desk";
import {Overlay} from "./beijing";

function Source({job}:{job:string}){
  const [finding,show]=useState("");
  useEffect(()=>{
    let live=true;
    api<{findings:string[]}>("result/"+job).then(d=>{if(live)show(d.findings.join(" "))}).catch(()=>{if(live)show("无法读取摘要。")});
    return ()=>{live=false};
  },[job]);
  return <p>{finding}</p>
}

function LogTable({rows}:{rows:Log[]}){
  return <div className="op-table"><table><thead><tr><th>操作时间</th><th>人员</th><th>操作</th><th>对象</th><th>记录</th></tr></thead>
    <tbody>{rows.map((r,i)=><tr key={i}><td>{stamp(r.created)}</td><td>{r.actor}</td><td>{r.action}</td><td>{r.subject?.slice(0,12)}</td><td>{r.note}</td></tr>)}</tbody></table>{!rows.length&&<p>暂无记录。</p>}</div>
}

export function Risks({board,selected,open,view,mutate,saving}:Edit&{board:Board;selected:string;open:(id:string)=>void;view:(j:Job)=>void}){
  const [filter,set]=useState(-1);
  const [word,search]=useState("");
  const [log,history]=useState<Log[]>([]);
  const [note,write]=useState("");
  const [error,fail]=useState("");
  const rows=board.risks.filter(r=>(filter<0||filter===r.state)&&(r.place+r.evidence.model+r.job).includes(word));
  const r=rows.find(x=>x.id===selected)??rows[0];
  const ev=r?.evidence;
  const source=board.jobs.find(j=>j.job===r?.job);
  useEffect(()=>{
    let live=true;
    write("");history([]);fail("");
    if(r)api<Log[]>("risk/"+r.id).then(v=>{if(live)history(v)}).catch(e=>{if(live)fail(e.message)});
    return ()=>{live=false};
  },[r?.id,r?.state]);
  return <><section className="op-line"><h2>内部演练提示 · {rows.length} 条</h2>
    <input placeholder="对象、模型或任务编号" value={word} onChange={e=>search(e.target.value)}/>
    <select aria-label="状态筛选" value={filter} onChange={e=>set(+e.target.value)}><option value={-1}>所有状态</option>{states.map((v,i)=><option key={v} value={i}>{v}</option>)}</select></section>
    <div className="op-split reverse"><section className="op-scroll"><RiskList rows={rows} open={(r:Risk)=>open(r.id)}/></section>
      {r&&ev&&<section><div className="op-line"><h2>{r.place}　{levels[r.severity]} · {states[r.state]}</h2><button disabled={!source} onClick={()=>source&&view(source)}>来源预报 ↗</button></div>
        <small>事件 {r.id.slice(0,10)} · {ev.version} · {ev.issue} 起报</small>
        <h3>{ev.start} – {ev.end}　首段持续达标</h3>
        <p>峰值覆盖 {pct(ev.peak)}，连续 {ev.rule.duration} 个时点至少 {pct(ev.rule.fraction)} 有效网格达到 {ev.threshold} dBZ。{ev.kind!=="area"?"仅统计已收录位置周边 "+ev.rule.radius+" km。":""}</p>
        <p>演练分级按峰值覆盖划分，达到 30% 为高、10% 为较高，其余为关注。需结合现场资料复核，不能据此认定道路积水。</p>
        {r.state<3&&<div className="op-line"><input value={note} maxLength={200} placeholder={r.state===1?"填写人工复核意见（必填）":"处置备注"} onChange={e=>write(e.target.value)}/>
          <button className="primary" disabled={saving||r.state===1&&!note.trim()} onClick={()=>mutate("risk/"+r.id,{state:r.state+1,note})}>标记为{states[r.state+1]}</button></div>}
        {source&&<details><summary>查看本轮智能研判摘要</summary><Source job={source.job}/></details>}
        <h3>处置记录</h3>{error&&<p role="alert">{error}</p>}<LogTable rows={log}/>
      </section>}
    </div></>
}

export function Registry({board,mutate,saving}:Edit&{board:Board}){
  const [name,pick]=useState("G6 京藏高速");
  const obj=board.objects[name];
  const [rule,set]=useState<Rule>(obj);
  function change(key:string){
    const id=Object.keys(board.objects).find(k=>k===key||board.objects[k].coord===key);
    if(id){pick(id);set(board.objects[id])}
  }
  return <div className="op-split"><section>
    <div className="op-line"><h2>交通对象 · {Object.keys(board.objects).length}</h2><b>{name}</b></div>
    <div className="op-network"><Overlay name={obj.coord} roads split choose={change}/></div>
    <small>© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · <a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md">Terrain Tiles</a>　已收录部分路段，桥梁位置为道路中点示意。</small>
  </section><section>
    <h2>监测配置</h2><label>当前对象<select value={name} onChange={e=>change(e.target.value)}>{Object.entries(board.objects).map(([key,o])=><option value={key} key={key}>{kind(o.kind)} · {key}{o.enabled?"":"（停用）"}</option>)}</select></label>
    <form onSubmit={e=>{e.preventDefault();void mutate("rule",{name,...rule})}}>
      <fieldset disabled={!board.admin||saving}>
        <label><input type="checkbox" checked={rule.enabled} onChange={e=>set({...rule,enabled:e.target.checked})}/>启用事件监测</label>
        {rule.kind!=="area"&&<label>监测半径（km）<input type="number" min=".5" max="10" step=".5" value={rule.radius} onChange={e=>set({...rule,radius:+e.target.value})}/></label>}
        <label>覆盖比例（%）<input type="number" min=".01" max="100" step=".01" value={Number((rule.fraction*100).toFixed(2))} onChange={e=>set({...rule,fraction:+e.target.value/100})}/></label>
        <label>连续时点数<input type="number" min="1" max="10" value={rule.duration} onChange={e=>set({...rule,duration:+e.target.value})}/></label>
        {board.admin&&<button className="primary">保存监测配置</button>}
      </fieldset>
    </form><small>用于后续新起报的业务事件，不回写已有预报。对话中的基础回波研判仍展示原始研究规则。</small>
  </section></div>
}

type User={name:string;enabled:number;admin:number};
type Health={gpu:string;model_available:Record<string,boolean>};
export function Manage({page,board,mutate,saving,view,chat}:Edit&{page:number;board:Board;view:(j:Job)=>void;chat:(id:string)=>void}){
  const [users,set]=useState<User[]>([]);
  const [logs,list]=useState<Log[]>([]);
  const [health,status]=useState<Health>();
  const [error,fail]=useState("");
  const [name,choose]=useState("");
  const [pwd,pass]=useState("");
  const [word,search]=useState("");
  const [revision,refresh]=useState(0);
  useEffect(()=>{
    let live=true;
    fail("");
    const action=page===9?api<User[]>("users").then(v=>{if(live)set(v)}):page===10?api<Log[]>("audit").then(v=>{if(live)list(v)}):page===8?api<Health>("health").then(v=>{if(live)status(v)}):null;
    action?.catch(e=>{if(live)fail(e.message)});
    return ()=>{live=false};
  },[page,revision]);
  async function update(action:string,user:string){
    if(await mutate("users",{name:user,action,password:pwd})){pass("");choose("");refresh(i=>i+1)}
  }
  if(page===7)return <section><div className="op-line"><h2>任务记录 · {board.jobs.length}</h2><input placeholder="模型、状态、时间或任务编号" value={word} onChange={e=>search(e.target.value)}/></div>
    <div className="op-table"><table><thead><tr>{["任务编号","预报模型","北京时间","提交时间","耗时","状态","操作"].map(t=><th key={t}>{t}</th>)}</tr></thead><tbody>
      {board.jobs.filter(j=>(j.label+j.status+j.issue+j.job).includes(word)).map(j=><tr key={j.job}><td title={j.job}>{j.job.slice(0,9)}</td><td>{j.label}</td><td>{j.issue}</td><td>{stamp(j.created)}</td><td>{j.elapsed?j.elapsed.toFixed(1)+" 秒":"—"}</td><td>{j.status}</td>
        <td><button onClick={()=>view(j)}>查看</button> <button disabled={!j.hasChat} onClick={()=>chat(j.chat)}>{j.hasChat?"研判":"对话已删除"}</button></td></tr>)}
    </tbody></table>{!board.jobs.length&&<p>暂无预报任务。</p>}</div></section>;
  return <section><div className="op-line"><h2>{page===8?"模型服务":page===9?"值班账号":"最近 300 条操作"}</h2><button onClick={()=>refresh(i=>i+1)}>刷新</button></div>
    {error&&<p role="alert">{error}</p>}
    {page===8&&board.models.map(m=>{
      const jobs=board.jobs.filter(j=>j.model===m.key&&j.elapsed);
      return <div key={m.key} className="op-model"><h3>{m.version}</h3><b>{health?(health.model_available[m.key]?"路径检查通过 · GPU "+health.gpu:"配置待检查"):"等待远端响应"}</b>
        <p>输入 {m.history} 帧 · {m.history===5?"组合反射率":"2 km dBZ / KDP / ZDR"} → 10 帧反射率 · 每帧 6 分钟</p>
        <small>本账号已完成 {jobs.length} 次{jobs.length?" · 平均耗时 "+(jobs.reduce((s,j)=>s+(j.elapsed??0),0)/jobs.length).toFixed(1)+" 秒":""}　冻结权重，跨域演练未校准</small></div>
    })}
    {page===9&&<>
      <form className="op-line" onSubmit={e=>{e.preventDefault();const exists=users.some(u=>u.name===name);if(!exists||confirm("确认重置 "+name+" 的密码并撤销该账号当前登录？"))void update(exists?"password":"create",name)}}>
        <input required minLength={2} maxLength={32} placeholder="账号" value={name} onChange={e=>choose(e.target.value)}/>
        <input type="password" autoComplete="new-password" required minLength={10} maxLength={128} placeholder="新密码（至少 10 位）" value={pwd} onChange={e=>pass(e.target.value)}/>
        <button disabled={saving} className="primary">{users.some(u=>u.name===name)?"重置密码":"创建值班员"}</button></form>
      {users.map(u=><div className="op-line op-model" key={u.name}><b>{u.name}</b><span>{u.admin?"管理员":"值班员"} · {u.enabled?"已启用":"已禁用"}</span>
        <button onClick={()=>choose(u.name)}>设置密码</button>
        {!u.admin&&<button disabled={saving} onClick={()=>{if(!u.enabled||confirm("确认禁用 "+u.name+" 并撤销登录？"))void update(u.enabled?"disable":"enable",u.name)}}>{u.enabled?"禁用":"启用"}</button>}</div>)}
    </>}
    {page===10&&<LogTable rows={logs}/>}
  </section>
}
