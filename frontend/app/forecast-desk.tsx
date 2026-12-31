import {useEffect,useState} from "react";
import {api,clock,levels,pct,pending,states,type Board,type Job,type Nav,type Result,type Risk} from "./operations";
import {Field,Observe} from "./monitor";

export function RiskList({rows,open}:{rows:Risk[];open:(r:Risk)=>void}){
  return <>{rows.map(r=><button className="op-risk" key={r.id} onClick={()=>open(r)}>
    <span className={"level level"+r.severity}>{levels[r.severity]}</span>
    <span><b>{r.place}</b><small>{r.evidence.model} · {r.evidence.start}–{r.evidence.end}</small></span>
    <span>{states[r.state]} ›</span></button>)}
    {!rows.length&&<p>暂无匹配的风险提示。</p>}</>
}

export function Trend({data,place,lead,seek}:{data:Result;place:string;lead:number;seek:(i:number)=>void}){
  const row=data.rows.find(r=>r.name===place);
  if(!row)return <p>该位置未启用监测，请选择清单中的对象。</p>;
  const max=Math.max(row.rule.fraction,...row.rates.map(v=>v??0));
  return <div className="op-trend"><div className="op-line"><b>{place} · 达阈覆盖</b><strong>{data.times[lead]}　{pct(row.rates[lead])}</strong></div>
    <div>{row.rates.map((v,i)=><button key={i} aria-pressed={lead===i} onClick={()=>seek(i)} title={data.times[i]+" "+pct(v)}>
      <i style={{height:v==null?0:Math.max(1,v/max*100)+"%",background:i===0?"#4277a2":(v??0)>=row.rule.fraction?"#d18432":"#199389"}}/>
      <small>{v===null?"—":i?"+"+i*6:"观测"}</small></button>)}</div>
    <small>分钟 · 覆盖门槛 {pct(row.rule.fraction)}　连续 {row.rule.duration} 个预报时点　— 缺测</small></div>
}

type DeskProps=Nav&{board:Board;home:boolean;cut:number;setCut:(v:number)=>void;ids:string[];setIds:(v:string[])=>void;refresh:()=>void;open:(r:Risk)=>void};
export function ForecastDesk({board:b,home,go,chat,ids,setIds,cut,setCut,refresh,open}:DeskProps){
  const [choice,model]=useState(ids.length===1?b.jobs.find(j=>j.job===ids[0])?.label??"both":"both");
  const [force,repeat]=useState(false);
  const [data,set]=useState<Record<string,Result>>({});
  const [place,choose]=useState("");
  const [lead,seek]=useState(0);
  const [playing,start]=useState(false);
  const [verify,compare]=useState(false);
  const [busy,saving]=useState(false);
  const [error,fail]=useState("");
  const completed=b.jobs.filter(j=>j.status==="完成");
  const jobs=home?completed.slice(0,1):ids.map(id=>b.jobs.find(j=>j.job===id)).filter((j):j is Job=>!!j);
  const ready=jobs.filter(j=>j.status==="完成").map(j=>j.job).join(",");
  useEffect(()=>{
    if(!ready)return;
    let live=true;
    Promise.all(ready.split(",").map(async id=>[id,await api<Result>("result/"+id)] as const)).then(pairs=>{
      if(live){set(Object.fromEntries(pairs));choose("")}
    }).catch(e=>{if(live)fail(e.message)});
    return ()=>{live=false};
  },[ready]);
  useEffect(()=>{
    if(!playing)return;
    const t=setInterval(()=>seek(i=>(i+1)%11),1100);
    return ()=>clearInterval(t);
  },[playing]);
  async function launch(){
    saving(true);fail("");start(false);seek(0);compare(false);
    try{
      const packet=await api<{ids:string[]}>("launch",{model:choice,cutoff:cut,force});
      setIds(packet.ids);repeat(false);refresh();
    }catch(e){fail((e as Error).message)}finally{saving(false)}
  }
  const main=jobs.find(j=>data[j.job]);
  const first=main?data[main.job]:undefined;
  const current=place||first?.rows[0]?.name||"";
  const risk=b.risks.filter(r=>r.job===main?.job);
  const objects=Object.values(b.objects).filter(o=>o.enabled);
  const pick=(name:string)=>{
    const bridge=Object.keys(b.objects).find(k=>b.objects[k].coord===name);
    choose(bridge??name);
  };
  return <>
    {home?<div className="op-metrics">{[
      ["监测行政区",objects.filter(o=>o.kind==="area").length,"交通路网",6],
      ["高速路段 / 桥梁",objects.filter(o=>o.kind==="road").length+" / "+objects.filter(o=>o.kind==="bridge").length,"监测对象",6],
      ["本轮风险提示",main?risk.length:"—",main?.label??"等待起报",4],
      ["待复核事件",b.risks.filter(r=>r.state<2).length,"所有任务",4],
    ].map(([key,v,h,i])=><button key={key} onClick={()=>go(+i)}><span>{key}</span><strong>{v}</strong><small>{h} ↗</small></button>)}</div>:
      <section><div className="op-line">
        <label>起报时间<select value={cut} onChange={e=>setCut(+e.target.value)}>{Array.from({length:12},(_,i)=><option key={i} value={10+i}>{clock(213+i*6)}</option>)}</select></label>
        <label>预报模型<select value={choice} onChange={e=>model(e.target.value)}><option value="both">双模型同步起报</option><option>MS_DIMNet</option><option>SARPolNet</option></select></label>
        <label><input type="checkbox" checked={force} onChange={e=>repeat(e.target.checked)}/> 重新推理</label>
        <button className="primary" disabled={busy} onClick={launch}>{busy?"提交中…":"开始预报 →"}</button></div>
        <small>北京 2025-07-05　两模型同一时刻提交，GPU 依次推理。默认复用已有结果；修改监测规则后请重新推理。两产品高度与网格不同，仅按时间对照。</small>
      </section>}
    {error&&<p role="alert">{error}</p>}
    {!home&&!!ids.length&&<div className="op-line">{jobs.map(j=><span key={j.job}>{j.label} · {j.issue} · {j.status} {j.elapsed?j.elapsed.toFixed(1)+" s":""} <button disabled={!j.hasChat} onClick={()=>chat(j.chat)}>{j.hasChat?"来源对话 ↗":"对话已删除"}</button></span>)}
      {jobs.some(pending)&&<small>等待远程结果，页面会自动更新。</small>}</div>}
    {first&&<section className="op-line">
      <button onClick={()=>start(!playing)}>{playing?"暂停":"▶ 播放"}</button>
      <select aria-label="监测对象" value={current} onChange={e=>choose(e.target.value)}>{first.rows.map(r=><option key={r.name}>{r.name}</option>)}</select>
      <div className="op-times">{first.times.map((t,i)=><button key={t} aria-pressed={lead===i} onClick={()=>{start(false);seek(i)}}>{i?"+"+6*i:"实况"}</button>)}</div>
      <b>{first.times[lead]} 北京时</b>
      {!home&&<button aria-pressed={verify} onClick={()=>compare(!verify)}>实况对照</button>}
    </section>}
    <div className={home?"op-split":"op-pair"}>
      {!jobs.length&&<section><Observe date="2025-07-05" minute={home?213:213+6*(cut-10)} product="CRF"/></section>}
      {jobs.map(j=>{
        const d=data[j.job];
        if(!d)return <section className="op-placeholder" key={j.job}>{j.label}　{j.status==="失败"?"起报失败，请核查模型服务。":j.status==="完成"?"读取结果…":j.status+"…"}</section>;
        const r=d.rows.find(v=>v.name===current);
        return <section key={j.job}>
          <Field caption={j.label+" · "+(j.label==="MS_DIMNet"?"组合反射率":"2 km 反射率")+" · "+d.times[lead]} image={d.images[lead]} place={r?.rule.coord??current} pick={pick}/>
          <Trend data={d} place={current} lead={lead} seek={seek}/>
          {!home&&<><p>{d.findings.join(" ")}</p>
            {verify&&(j.cutoff+lead<=cut?<Observe date="2025-07-05" minute={213+6*(j.cutoff+lead-10)} product={j.label==="MS_DIMNet"?"CRF":"dBZ"}/>:<p>模拟时钟尚未到达目标时刻。请在上方推进时间后对照。</p>)}</>}
        </section>
      })}
      {home?<div className="op-stack"><section>
        <div className="op-line"><h2>值班摘要</h2><button onClick={()=>chat(main?.hasChat?main.chat:undefined)}>智能研判 ↗</button></div>
        <p>{first?.findings.join(" ")||"当前显示 03:33 的历史观测。请先起报，查看未来一小时行政区与高速沿线回波变化。"}</p>
        <button className="primary" onClick={()=>{if(main){setIds([main.job]);setCut(main.cutoff)}go(3)}}>短临预报 →</button>
      </section><section><div className="op-line"><h2>本轮重点对象</h2><button onClick={()=>go(4)}>全部事件</button></div>
        <RiskList rows={risk.slice(0,6)} open={open}/></section></div>:
        !jobs.length&&<section><h2>预报说明</h2>{b.models.map(m=><div key={m.key}><h3>{m.label}</h3>
          <p>{m.label==="MS_DIMNet"?"组合反射率 · 101 × 101":"2 km dBZ、KDP、ZDR · 256 × 256"}</p><small>{m.history} 帧输入 → 10 帧外推 · 每帧 6 分钟</small></div>)}</section>}
    </div>
    {first&&!home&&<section><h2>对象预报对照</h2><div className="op-table"><table><thead><tr><th>对象</th>{jobs.filter(j=>data[j.job]).map(j=><th key={j.job}>{j.label} · 首段关注 / 峰值覆盖</th>)}</tr></thead><tbody>
      {first.rows.map(r=><tr key={r.name}><td><button onClick={()=>choose(r.name)}>{r.name}</button></td>{jobs.filter(j=>data[j.job]).map(j=>{
        const d=data[j.job],v=d.rows.find(row=>row.name===r.name);
        return <td key={j.job}>{v?(v.runs[0]?.map(i=>d.times[i]).join("–")??(v.rates.includes(null)?"资料不足":"未持续达标"))+" / "+pct(v.peak):"未监测"}</td>
      })}</tr>)}
    </tbody></table></div></section>}
  </>
}
