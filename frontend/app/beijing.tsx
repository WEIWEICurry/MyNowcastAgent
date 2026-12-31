import { useEffect, useState } from "react";

type Region = {
  name:string; kind:string; partial:boolean; peak:number|null; changes?:({old:number;new:number}|null)[]; rates:(number|null)[]; valid:number[]; runs:number[][];
};
export type Beijing = {
  marks?:Record<string,{time:string;status:string;note:string}>; times:string[]; model:string; last:boolean; place:string|null; kind:string; rows:Region[];
};
type Feature = {kind:string; geometry:{coordinates:unknown}};
let source: Promise<Record<string,Feature>>|undefined;

function pathData(points:unknown):string {
  if (!Array.isArray(points)||!points.length) return "";
  if (typeof points[0][0] !== "number") return points.map(pathData).join(" ");
  return "M"+points.map(([x,y])=>[((x-115.4)*1000/2.2).toFixed(2),((41.1-y)*1000/1.7).toFixed(2)].join(",")).join("L");
}

// Positions in a 1000-unit north-up viewBox. Callouts point to the actual road.
const districts: [string,number,number][] = [
  ["延庆",299,327],["怀柔",541,268],["密云",718,329],["平谷",805,535],
  ["昌平",319,551],["顺义",595,555],["门头沟",172,657],["房山",195,802],
  ["海淀",369,628],["朝阳",521,660],["通州",620,755],["大兴",544,836],
  ["石景山",310,691],["丰台",410,766],["西城",412,683],["东城",474,705],
];
const routes: [string,number,number,number,number][] = [
  ["G6 京藏高速",277,472,166,499],["G7 京新高速",383,585,474,576],
  ["G45 京承高速",716,414,833,389],["G4 京港澳高速",306,862,311,912],
  ["G5 京昆高速",227,867,106,870],["G3 京台高速",478,845,623,914],
  ["G45 大兴段",406,923,466,967],
];
const bridges: [string,string,number,number,number,number][] = [
  ["G6","八达岭大桥",116.01479,40.34561,165,398],
  ["G6","南口二号桥",116.12033,40.25463,380,423],
  ["G7","西二旗桥",116.29746,40.05459,511,620],
  ["G4","宛平桥",116.21876,39.84415,255,747],
  ["G45","北石槽桥",116.52520,40.23760,487,463],
  ["G45","密云桥",116.82761,40.34390,703,485],
];

export function Overlay({name,roads,choose,split,areas=true}:{name:string;roads:boolean;choose:(s:string)=>void;split:boolean;areas?:boolean}) {
  const [features,setFeatures]=useState<Record<string,Feature>>({});
  const [error,setError]=useState(false);
  useEffect(()=>{
    source??=fetch("/beijing.json").then(r=>r.json()).then(data=>data.features);
    source.then(setFeatures).catch(()=>{source=undefined;setError(true)});
  },[]);
  const point = name.includes(",") ? name.split(",").map(Number) : null;
  if(error) return <strong role="alert">地理图层不可用</strong>;
  return <svg viewBox="0 0 1000 1000" className="bj-layer" aria-label="北京行政区与部分高速公路">
    {Object.entries(features).map(([key,f])=>{
      const road=f.kind==="road";
      if((road&&!roads)||(!road&&!areas)) return null;
      const selected=key===name||(!split&&key==="G45 大兴段"&&name==="G45 京承高速");
      const d=pathData(f.geometry.coordinates);
      return <g key={key}>
        {(road||selected)&&<path d={d} fill="none" stroke="#fff" strokeWidth={selected?12:7}/>}
        <path d={d} fill="none" stroke={selected?"#dc4609":road?"#086555":"#33465499"}
          strokeWidth={selected?7:road?4:1.7} strokeLinejoin="round"/>
      </g>;
    })}
    <g className="bj-text" fontSize="26" fill="#364958">
      {areas&&districts.map(([label,x,y])=><text key={label} x={x} y={y} onClick={()=>choose(label+"区")} style={{cursor:"pointer",pointerEvents:"all",fontWeight:label+"区"===name?900:550}}
        fill={label+"区"===name?"#b43d0a":undefined}>{label}</text>)}
    </g>
    {roads&&bridges.map(([ref,label,lon,lat,x,y])=>{
      const a=(lon-115.4)*1000/2.2,b=(41.1-lat)*1000/1.7;
      return <g key={label} className="bj-call" onClick={()=>choose(lon+","+lat)}>
        <title>{ref} {label} · 选择附近约 2 km</title>
        <path d={"M"+a+" "+b+"L"+x+" "+y} stroke="#534735" strokeWidth="2"/>
        <circle cx={a} cy={b} r="7" fill="#ffbd33" stroke="#362e28" strokeWidth="3"/>
        <text x={x} y={y} className="bj-text" pointerEvents="bounding-box" fontSize="23" fill="#603713">{label}</text>
      </g>
    })}
    {roads&&routes.map(([key,a,b,x,y])=>{
      const target=!split&&key==="G45 大兴段"?"G45 京承高速":key;
      const [ref,label]=key.split(" ");
      const color=target===name?"#b83d0a":"#006452";
      return <g key={key} className="bj-call" onClick={()=>choose(target)}>
        <title>选择 {key}</title>
        <path d={"M"+a+" "+b+"L"+x+" "+y} stroke={color} strokeWidth="3"/>
        <rect x={x-84} y={y-20} width="168" height="40" rx="8" fill={color} stroke="#fff" strokeWidth="3"/>
        <text x={x} y={y} textAnchor="middle" dominantBaseline="central" fontSize="25" fill="white" fontWeight="700">{ref} {label}</text>
      </g>;
    })}
    {point && <circle cx={(point[0]-115.4)*1000/2.2} cy={(41.1-point[1])*1000/1.7} r={14} stroke="white" strokeWidth="5" fill="#bd3e00"/>}
    <g transform="translate(50 65)" fill="#193249"><path d="M0 -22L-13 19L0 11L13 19Z"/><text y="-26" textAnchor="middle" fontSize="25">N</text></g>
  </svg>;
}

export function Locations({data,lead,place,choose,send}:{data:Beijing;lead:number;place:string;choose:(v:string)=>void;send?:(s:string)=>void}) {
  const row=data.rows.find(r=>r.name===place);
  const rate=row?.rates[lead];
  const bridge=bridges.find(([, ,lon,lat])=>place===lon+","+lat);
  const split=data.rows.some(r=>r.name==="G45 大兴段");
  return <div className="bj-region">
    <div><b>北京 · {data.times[lead]}</b>　{lead?"预报":"观测"}　北 ↑
      <select value={place} aria-label="研判位置" onChange={e=>choose(e.target.value)}>
        <option value="">选择行政区、路段或桥梁</option>
        <optgroup label="桥梁附近 · 约 2 km">
          {bridges.map(([ref,label,lon,lat])=><option key={label} value={lon+","+lat}>{ref} {label}</option>)}
        </optgroup>
        {["area","road","point"].map((k,i)=><optgroup key={k} label={["行政区","高速部分路段 · 约 2 km 缓冲区","坐标附近"][i]}>
          {data.rows.filter(r=>r.kind===k && !(bridge && r.name===place)).map(r=><option key={r.name}>{r.name}</option>)}
        </optgroup>)}
      </select>
      {send&&place&&<button onClick={()=>send("研判 "+place+" 的降水回波")}>研判此处</button>}
    </div>
    {bridge&&!row&&<div>{bridge[1]} · {place}　点击研判此处查询附近约 2 km 的回波</div>}
    {!split&&place.startsWith("G45")&&<div>旧报告的 G45 统计合并京承和大兴路段，请重新研判以分开查看。</div>}
    {row&&<div>{bridge?.[1]??row.name} {row.partial?"· 仅图内已收录部分":""}　有效网格 {(row.valid[lead]*100).toFixed(1)}%　达阈覆盖 {rate==null?"证据不足":(rate*100).toFixed(2)+"%"}
      {row.runs.map(([a,b])=><span key={a}>　持续达标 {data.times[a]}–{data.times[b]}</span>)}</div>}
    <small>115.4–117.6°E · 39.4–41.1°N　示意图层 © <a target="_blank" rel="noreferrer" href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> · ODbL　地形 <a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md">Terrain Tiles</a></small>
  </div>;
}
