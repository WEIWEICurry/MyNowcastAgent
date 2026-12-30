import { Overlay } from "./beijing";
import { useEffect, useRef, useState } from "react";

const colors = ["#0a1b30","#133558","#1e578b","#287dca","#34b5e4","#36dfcc","#22c487","#77db67","#bfdf59","#ffe474","#ffb54d","#fb783b","#ee444b","#c52462","#be68df","#f4baff"];
const palette = colors.map(c=>parseInt(c.slice(1),16));
const dimension = (image:string) => image.startsWith("z:") ? Number(image.split(":",2)[1]) : 36;

async function decode(image:string) {
  const raw = Uint8Array.from(atob(image.split(":").at(-1)!), c=>c.charCodeAt(0));
  if (!image.startsWith("z:")) return raw;
  const stream = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

type ViewProps = {
  location?:string; image:string; focus:string; select:(name:string)=>void; caption:string; grid:boolean;
};
function Radar({location,image,focus,select,caption,grid}:ViewProps) {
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
        const rgb = v===0 ? 0x637389 : palette[Math.min(15,Math.floor((v-1)*16/254))];
        frame.data.set([rgb>>16,(rgb>>8)&255,rgb&255,255],i*4);
      });
      ctx.putImageData(frame,0,0);
    }).catch(()=>{if(!cancelled) setFailed(true);});
    return ()=>{cancelled=true;};
  },[image,size]);
  return <div className="radar-layer">
    <div className="radar-caption"><b>{caption}</b><span>{size===36?"旧版块峰值":size+" × "+size}</span></div>
    <div className={"duty-map"+(grid?"":" plain-map")} style={{gridTemplateColumns:tracks,gridTemplateRows:tracks}}>
      <canvas ref={ref} width={size} height={size} aria-label={caption+" · 回波图"}/>
      {location!==undefined && <Overlay name={location}/>}
      {Array.from({length:9},(_,i)=>{
        const name="ABC"[Math.floor(i/3)]+(1+i%3);
        return <button key={name} aria-pressed={name===focus} onClick={()=>select(name)}
          aria-label={name+" "+caption}><span>{name}</span></button>;
      })}
      {failed && <strong role="alert">图层读取失败</strong>}
    </div>
  </div>;
}

export default function RadarView({location,image,prior,focus,select,lead,cutoff,dbz}:Omit<ViewProps,"caption"|"grid"> & {
  prior?:string; lead:number; cutoff:number; dbz:boolean;
}) {
  const [grid,setGrid]=useState(true);
  const [paired,setPaired]=useState(true);
  const [large,setLarge]=useState(false);
  const shared={location,focus,select,grid};
  return <div className={"radar-view"+(large?" large":"")}>
    <div className="radar-tools"><strong>第 {cutoff+lead} 帧 · {lead?"+"+lead*6+" 分钟":"当前实况"}</strong>
      <div>
        <button aria-pressed={grid} onClick={()=>setGrid(!grid)}>网格</button>
        <button disabled={!prior} aria-pressed={!!prior&&paired} onClick={()=>setPaired(!paired)}>同帧对照</button>
        <button onClick={()=>setLarge(!large)}>{large?"还原":"放大"}</button>
      </div>
    </div>
    <div className="radar-layers">
      {paired && prior && <Radar {...shared} image={prior} caption={"上轮预报 · +"+(lead+1)*6+" 分"}/>}
      <Radar {...shared} image={image} caption={lead?"本轮预报 · +"+lead*6+" 分":"已到实况"}/>
    </div>
    <div className="radar-key">{colors.map(c=><i key={c} style={{background:c}}/>)}</div>
    <div className="radar-ticks">{(dbz?[0,20,40,60,80]:[0,0.25,0.5,0.75,1]).map(t=><span key={t}>{t}</span>)}</div>
    <div className="radar-footer">{dbz?"反射率 · dBZ":"归一化回波强度"}　灰色为无效像素　·　{location!==undefined?"北京雷达拼图":"图像坐标"}</div>
  </div>;
}
