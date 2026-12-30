"use client";

import { Locations, type Beijing } from "./beijing";
import RadarView from "./radar-view";
import { useEffect, useState } from "react";

type Point = { intensity?: number | null; valid: number; hits: number | null; rate: number | null };
type Zone = {
  name: string; status: string; delta?: string; incomplete: boolean;
  peak: number | null; runs: number[][]; series: Point[];
  changes: ({ old: number; new: number; valid: number } | null)[];
};
export type Duty = {
  beijing?: Beijing;
  case_id: string; cutoff: number; version: string; unit: string; threshold: number | null;
  rule?: string; priorImages?: string[]; findings?: string[]; area: number; duration: number; images: string[]; rows: Zone[]; k: number;
  minutes: number; selected: string[]; focus: string; lead: number; job: string; previousJob?: string;
  draft: string | null; marks: Record<string, {status: string; note: string; cutoff: number}>;
  references?: {id: string; fact: string}[];
};
const pct = (v: number | null) => v === null ? "缺测" : (v*100).toFixed(2)+"%";
const when = (i: number) => i === 0 ? "实况" : "+"+i*6;
export default function DutyCard({data:d, text, send}: {data:Duty; text:string; send?:(s:string)=>void}) {
  const bj=d.beijing;
  const [place,choosePlace]=useState(bj?.place??"");
  const [focus, setFocus] = useState(d.focus);
  const [lead, setLead] = useState(d.lead);
  const [playing, setPlaying] = useState(false);
  const [all, setAll] = useState(false);
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!playing) return;
    const id = window.setInterval(() => setLead(i => (i+1)%d.images.length), 1000);
    return () => window.clearInterval(id);
  }, [playing,d.images.length]);
  const zone = d.rows.find(r => r.name === focus)!;
  const point = zone.series[lead];
  const change = zone.changes[lead];
  const max = Math.max(d.area,...zone.series.map(p => p.rate ?? 0));
  const mark = d.marks[focus];
  const [headline,...details] = text.split("\n");
  const choose = (i:number) => {setPlaying(false); setLead(i);};
  function select(name:string) {
    setFocus(name);
    setNote("");
  }
  const peakLead = zone.series.findIndex((v,i)=>i>0 && v.rate===zone.peak);
  const shortList = d.rows.slice(0,Math.max(3,d.selected.length));
  if (!shortList.includes(zone)) shortList.push(zone);
  return <section className="forecast-report duty">
    <header><div><small>{bj?"北京历史演练 · 2025-07-05 "+bj.times[0]+" 北京时间 · 跨域未校准":d.case_id+" · 第 "+d.cutoff+" 帧起报"}　·　{d.version}</small>
      <h3>{d.selected.length ? headline : "暂无确认的优先区域"}</h3></div>
      <b>{d.minutes} 分钟 · {d.k} 个名额</b></header>
    {d.findings?.map(t=><div key={t} className="finding">{t}</div>)}
    {bj && <Locations data={bj} lead={lead} place={place} choose={choosePlace} send={send}/>}
    <div className="duty-layout">
      <RadarView location={bj?place:undefined} image={d.images[lead]} prior={d.priorImages?.[lead]} select={select} focus={focus} lead={lead} cutoff={d.cutoff} dbz={d.unit==="dBZ"}/>
      <div className="duty-list">
        <div className="duty-label"><strong>网格复核顺序</strong><button onClick={()=>setAll(!all)}>{all?"收起":"全部 9 区"}</button></div>
        {(all?d.rows:shortList).map(r=>
          <button className="duty-row" key={r.name} aria-pressed={r.name===focus} onClick={()=>select(r.name)}>
            <strong>{r.name}</strong>
            <span>{r.runs.length ? r.runs[0].map(when).join(" 至 ")+" 分" : r.status}
              <small>{r.delta} {r.runs.length ? r.status : ""} {d.marks[r.name]?.status}</small></span>
            <span>{pct(r.peak)}<small>峰值覆盖</small></span>
          </button>)}
        <small>按首段起点、峰值覆盖、编号排序</small>
        <div className="zone-metrics">
          <div><small>{focus} · {when(lead)}{lead?" 分":""}覆盖</small><strong>{pct(point.rate)}</strong></div>
          <button disabled={peakLead<1 || !zone.peak} onClick={()=>choose(peakLead)}><small>峰值时效 ↗</small><strong>{peakLead>0 && zone.peak ? when(peakLead)+" 分":"—"}</strong></button>
        </div>
        {send && <div className="zone-ask">
          <button onClick={()=>send(focus+" 的覆盖趋势如何？")}>分析 {focus} 趋势</button>
          {d.selected.some(x=>x!==focus) && <button onClick={()=>send("对比 "+focus+" 和 "+d.selected.find(x=>x!==focus)+"，应该先看哪里？")}>对比 {d.selected.find(x=>x!==focus)}</button>}
          {point.intensity!=null && <button onClick={()=>send("哪个网格回波最强？")}>最强回波</button>}
          {d.previousJob && <button onClick={()=>send("哪个网格的预报修订幅度最大？")}>最大修订</button>}
        </div>}
      </div>
    </div>
    <div className="duty-label"><strong>{focus} · 达阈值覆盖率　<small>间隔 6 分钟　虚线 {pct(d.area)}</small></strong>
      {d.images.length>1 && <button onClick={()=>setPlaying(!playing)}>{playing?"暂停":"▶ 播放"}</button>}</div>
    <div className="duty-bars">{zone.series.map((p,i)=>
      <button key={i} aria-pressed={i===lead} onClick={()=>choose(i)} title={when(i)+" · "+pct(p.rate)}>
        <i style={{height:(p.rate??0)*100/max+"%",background:i===0?"#31a48e":(p.rate??0)>=d.area?"#3469da":"#b0c4ec"}}/>
        {p.rate!==null && <em style={{bottom:p.rate*100/max+"%"}}>{pct(p.rate)}</em>}
        <span>{bj?bj.times[i]:p.rate===null?"—":when(i)}</span>
      </button>)}
      <div style={{bottom:d.area/max*100+"%"}}/>
    </div>
    <div className="duty-readout">
      <strong>{pct(point.rate)}</strong>　{point.hits??"—"} / {point.valid} 有效像素　·　{zone.status}
      {point.intensity!=null && <>　·　区内峰值 {point.intensity.toFixed(3)} {d.unit}</>}
      {zone.incomplete && " · 资料不完整或时段过短"}
      <div>{change ? <>{lead?"同一目标两轮预报":"上轮预报与当前实况"}　{pct(change.old)} → {pct(change.new)}　共同有效 {change.valid} 像素</> : "暂无可比的上一轮证据"}</div>
      {zone.runs.map(([a,b])=><div key={a}>达标 {when(a)} 至 {when(b)} 分钟，{when(a+d.duration-1)} 分钟确认</div>)}
      {mark && <div>第 {mark.cutoff} 帧人工标记 · {mark.status} {mark.note}</div>}
    </div>
    <div className="duty-copy"><strong>本轮解读 · {d.focus}</strong>{details.filter(line=>!d.findings?.includes(line)).map((line,i)=><div key={i}>{line}</div>)}
      {d.references?.map(r=><div key={r.id}>{r.fact} <small>证据 · {r.id.split("_")[0]} {r.id.endsWith("trend")?"覆盖变化":r.id.endsWith("peak")?"峰值时效":"连续时点"}</small></div>)}</div>
    <details><summary>判定依据与任务记录</summary>
      {d.rule} · {d.version} · {d.threshold===null?"无有效阈值":d.threshold.toFixed(4)+" "+d.unit} 及以上的正回波占区内有效像素至少 {pct(d.area)}，连续 {d.duration} 个时点。有效率不足 80% 记缺测。虚线为覆盖门槛。
      <div>当前 {d.job}</div>{d.previousJob && <div>上轮 {d.previousJob}</div>}
    </details>
    {d.draft && <div className="duty-draft"><strong>交班草稿 · 待确认</strong>{"\n"}{d.draft}</div>}
    {send && <>
      <div className="duty-actions">
        {[18,30,60].map(m=><button key={m} disabled={d.minutes===m} onClick={()=>send("复核清单改为前"+m+"分钟")}>{m} 分钟</button>)}
        <select aria-label="复核名额" value={d.k} onChange={e=>send("名额改为"+e.target.value)}>
          {d.rows.map((_,i)=><option key={i} value={i+1}>{i+1} 个名额</option>)}
        </select>
        <button disabled={bj?.last} onClick={()=>send("推进一帧，复核 "+(place||focus))}>推进一帧 →</button>
        {bj&&<button onClick={()=>send("切换到 "+(bj.model==="SARPolNet"?"MS_DIMNet":"SARPolNet")+" 同时刻起报")}>切换模型</button>}
        <button onClick={()=>send(d.draft?"确认交班":"生成交班稿")}>{d.draft?"确认交班":"生成交班稿"}</button>
      </div>
      <div className="duty-actions">
        <input placeholder={focus+" 人工备注（可选）"} maxLength={200} value={note} onChange={e=>setNote(e.target.value)}/>
        {["待核实","已查看"].map(s=><button key={s} onClick={()=>send(focus+" 标记"+s+"，备注："+note)}>{s}</button>)}
      </div>
    </>}
    <small>历史演练仅供回波复核，无法据此判断道路积水或通行状态。</small>
  </section>;
}
