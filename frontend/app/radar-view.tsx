import { Overlay, type Beijing } from "./beijing";
import { useEffect, useRef, useState } from "react";

const colors = ["#0a1b30","#133558","#1e578b","#287dca","#34b5e4","#36dfcc","#22c487","#77db67","#bfdf59","#ffe474","#ffb54d","#fb783b","#ee444b","#c52462","#be68df","#f4baff"];
const palette = colors.map(c=>parseInt(c.slice(1),16));
export const reflectivity = ["#3015ed","#467eef","#37affd","#00e2ed","#60f555","#00ca00","#008700","#ffef00","#e7be00","#ff9300","#fc180c","#ce1006","#a61108","#ed12de","#9300b2","#b292ee"];
const radarPalette = reflectivity.map(c=>parseInt(c.slice(1),16));
const dimension = (image:string) => image.startsWith("z:") ? Number(image.split(":",2)[1]) : 36;

export async function decode(image:string) {
  const raw = Uint8Array.from(atob(image.split(":").at(-1)!), c=>c.charCodeAt(0));
  if (!image.startsWith("z:")) return raw;
  const stream = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

type ViewProps = {
  areas?:boolean; low?:number; beijing?:Beijing; choose:(v:string)=>void; roads:boolean; location?:string; image:string; focus:string; select:(name:string)=>void; caption:string; grid:boolean;
};
export function Radar({areas,low,beijing,choose,roads,location,image,focus,select,caption,grid}:ViewProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [failed,setFailed] = useState(false);
  const size = dimension(image);
  const tracks = [0,1,2].map(i=>Math.floor((size+2-i)/3)+"fr").join(" ");
  useEffect(()=>{
    let cancelled = false;
    const ctx = ref.current?.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0,0,size,size);
    setFailed(false);
    decode(image).then(bytes=>{
      if (cancelled) return;
      if (bytes.length !== size*size) throw Error("bad radar dimensions");
      const frame = ctx.createImageData(size,size);
      bytes.forEach((v,i)=>{
        const rgb = v===0 ? 0x8696a6 : (beijing?radarPalette:palette)[Math.min(15,Math.floor((v-1)*16/254))];
        frame.data.set([rgb>>16,(rgb>>8)&255,rgb&255,beijing?(v===0?77:v===1&&!low?0:223):255],i*4);
      });
      ctx.putImageData(frame,0,0);
    }).catch(()=>{if(!cancelled) setFailed(true);});
    return ()=>{cancelled=true;};
  },[image,size,beijing,low]);
  return <div className="radar-layer">
    <div className="radar-caption"><b>{caption}</b><span>{size===36?"旧版块峰值":size+" × "+size}</span></div>
    <div className={"duty-map"+(grid?"":" plain-map")} style={{gridTemplateColumns:tracks,gridTemplateRows:tracks}}>
      <canvas ref={ref} width={size} height={size} aria-label={caption+" · 回波图"}/>
      {beijing && <Overlay areas={areas} name={location??""} roads={roads} choose={choose} split={!beijing.rows.length||beijing.rows.some(r=>r.name==="G45 大兴段")}/>}
      {Array.from({length:9},(_,i)=>{
        const name="ABC"[Math.floor(i/3)]+(1+i%3);
        return <button key={name} aria-pressed={name===focus} onClick={()=>select(name)}
          aria-label={name+" "+caption}><span>{name}</span></button>;
      })}
      {failed && <strong role="alert">图层读取失败</strong>}
    </div>
  </div>;
}

export default function RadarView({beijing,choose,location,image,prior,focus,select,lead,cutoff,dbz}:Omit<ViewProps,"caption"|"grid"|"roads"> & {
  prior?:string; lead:number; cutoff:number; dbz:boolean;
}) {
  const [grid,setGrid]=useState(!beijing);
  const [roads,setRoads]=useState(true);
  const [paired,setPaired]=useState(!beijing);
  const [large,setLarge]=useState(false);
  const shared={beijing,choose,roads,location,focus,select,grid};
  return <div className={"radar-view"+(beijing?" bj-view":"")+(large?" large":"")}>
    <div className="radar-tools"><strong>{beijing?(beijing.model==="MS_DIMNet"?"组合反射率":"2 km 反射率")+" · "+beijing.times[lead]+" 北京时间":"第 "+(cutoff+lead)+" 帧 · "+(lead?"+"+lead*6+" 分钟":"当前实况")}</strong>
      <div>
        {beijing&&<button aria-pressed={roads} onClick={()=>setRoads(!roads)}>高速与桥梁</button>}
        <button aria-pressed={grid} onClick={()=>setGrid(!grid)}>网格</button>
        <button disabled={!prior} aria-pressed={!!prior&&paired} onClick={()=>setPaired(!paired)}>同帧对照</button>
        <button onClick={()=>setLarge(!large)}>{large?"还原":"放大"}</button>
      </div>
    </div>
    <div className="map-sheet">
    <div className="radar-layers">
      {paired && prior && <Radar {...shared} image={prior} caption={"上轮预报 · +"+(lead+1)*6+" 分"}/>}
      <Radar {...shared} image={image} caption={lead?"本轮预报 · +"+lead*6+" 分":"已到实况"}/>
    </div>
    {beijing&&<div className="bj-key"><b>dBZ</b>{reflectivity.map((color,i)=>
      <div key={color}><i style={{background:color}}/><span>{i===15?"≥75":5*i}</span></div>)}</div>}
    </div>
    {beijing?<div className="bj-notes">绿色线为已收录高速，黄点为桥梁。点击标注选择位置。<br/>灰蓝为缺测，透明为零值或低于显示精度。色标标注各档下限。</div>:<>
    <div className="radar-key">{colors.map(c=><i key={c} style={{background:c}}/>)}</div>
    <div className="radar-ticks">{(dbz?[0,20,40,60,80]:[0,0.25,0.5,0.75,1]).map(t=><span key={t}>{t}</span>)}</div>
    <div className="radar-footer">{dbz?"反射率 · dBZ":"归一化回波强度"}　灰色为无效像素　·　图像坐标</div></>}
  </div>;
}
