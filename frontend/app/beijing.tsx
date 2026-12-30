import { useEffect, useState } from "react";

type Region = {
  name:string; kind:string; partial:boolean; rates:(number|null)[]; valid:number[]; runs:number[][];
};
export type Beijing = {
  times:string[]; model:string; last:boolean; place:string|null; kind:string; rows:Region[];
};
type Feature = {kind:string; geometry:{coordinates:unknown}};
let source: Promise<Record<string,Feature>>|undefined;

function pathData(points:unknown):string {
  if (!Array.isArray(points)||!points.length) return "";
  if (typeof points[0][0] !== "number") return points.map(pathData).join(" ");
  return "M"+points.map(([x,y])=>[((x-115.4)*1000/2.2).toFixed(2),((41.1-y)*1000/1.7).toFixed(2)].join(",")).join("L");
}

export function Overlay({name}:{name:string}) {
  const [features,setFeatures]=useState<Record<string,Feature>>({});
  useEffect(()=>{
    source??=fetch("/beijing.json").then(r=>r.json()).then(data=>data.features);
    source.then(setFeatures).catch(()=>{source=undefined;});
  },[]);
  const point = name.includes(",") ? name.split(",").map(Number) : null;
  return <svg viewBox="0 0 1000 1000" className="bj-layer" aria-label="北京行政区与部分高速公路">
    {Object.entries(features).map(([key,f])=><path key={key} d={pathData(f.geometry.coordinates)}
      fill={key===name && f.kind==="area"?"#facc1530":"none"} fillRule="evenodd"
      stroke={key===name?"#ffdf57":f.kind==="road"?"#ffffffaa":"#c2e0f78a"}
      strokeWidth={key===name?7:f.kind==="road"?2.7:1.7}/>)}
    {point && <circle cx={(point[0]-115.4)*1000/2.2} cy={(41.1-point[1])*1000/1.7} r={10} stroke="black" fill="#ffdc43"/>}
  </svg>;
}

export function Locations({data,lead,place,choose,send}:{data:Beijing;lead:number;place:string;choose:(v:string)=>void;send?:(s:string)=>void}) {
  const row=data.rows.find(r=>r.name===place);
  const rate=row?.rates[lead];
  return <div className="bj-region">
    <div><b>北京 · {data.times[lead]}</b>　{lead?"预报":"观测"}　北 ↑
      <select value={place} aria-label="研判位置" onChange={e=>choose(e.target.value)}>
        <option value="">选择行政区或高速路段</option>
        {["area","road","point"].map((k,i)=><optgroup key={k} label={["行政区","高速部分路段 · 约 2 km 缓冲区","坐标附近"][i]}>
          {data.rows.filter(r=>r.kind===k).map(r=><option key={r.name}>{r.name}</option>)}
        </optgroup>)}
      </select>
      {send&&row&&<button onClick={()=>send("研判 "+place+" 的降水回波")}>研判此处</button>}
    </div>
    {row&&<div>{row.name} {row.partial?"· 仅图内已收录部分":""}　有效网格 {(row.valid[lead]*100).toFixed(1)}%　达阈覆盖 {rate==null?"证据不足":(rate*100).toFixed(2)+"%"}
      {row.runs.map(([a,b])=><span key={a}>　持续达标 {data.times[a]}–{data.times[b]}</span>)}</div>}
    <small>115.4–117.6°E · 39.4–41.1°N　示意图层 © <a target="_blank" rel="noreferrer" href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> · ODbL</small>
  </div>;
}
