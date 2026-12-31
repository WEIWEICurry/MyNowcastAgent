import {useEffect,useState,useRef} from "react";
import {Radar,decode,reflectivity} from "./radar-view";
import {api,clock,pct,stamp,type Inventory,type Preview} from "./operations";

const base={times:[],model:"",last:false,place:null,kind:"area",rows:[]};
const unit=(key:string)=>key==="KDP"?"°/km":key==="ZDR"?"dB":"dBZ";
export function Field({image,caption,place,pick,preview}:{image:string;caption:string;place:string;pick:(v:string)=>void;preview?:Preview}){
  const [roads,toggle]=useState(true);
  const [areas,borders]=useState(true);
  const [read,setRead]=useState("");
  const low=preview?.low??0, step=((preview?.high??80)-low)/16;
  const units=unit(preview?.product??"CRF");
  useEffect(()=>setRead(""),[image]);
  return <div className="op-field bj-view">
    <div className="op-line"><b>{caption}</b><span>
      <button aria-pressed={areas} onClick={()=>borders(!areas)}>区界</button>
      <button aria-pressed={roads} onClick={()=>toggle(!roads)}>路网</button></span></div>
    <div onClick={async e=>{
      if(!preview)return;
      const el=e.currentTarget.querySelector("canvas")!;
      const box=el.getBoundingClientRect();
      const x=Math.floor((e.clientX-box.left)*256/box.width), y=Math.floor((e.clientY-box.top)*256/box.height);
      if(x<0||x>=256||y<0||y>=256)return;
      const bytes=await decode("z:256:"+preview.values);
      const v=new DataView(bytes.buffer,bytes.byteOffset).getFloat32(4*(y*256+x),true);
      if(el.isConnected)setRead((115.4+(x+.5)*2.2/256).toFixed(3)+"°E　"+(41.1-(y+.5)*1.7/256).toFixed(3)+"°N　"+(Number.isFinite(v)?v.toFixed(2)+" "+units:"缺测"));
    }}>
      <Radar caption={preview?"观测 · 点击地图取样":"北京 BJXCN"} beijing={base} location={place} image={image} low={low}
        focus="" grid={false} roads={roads} areas={areas} select={()=>{}} choose={pick}/>
    </div>
    <div className="op-key">{reflectivity.map((c,i)=><span key={c} style={{borderColor:c}}>{i%2===0?low+i*step:""}</span>)}{units}</div>
    <small>{read||place||"北向上 · 灰蓝为缺测"}　© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · <a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md">Terrain Tiles</a></small>
  </div>
}

export function Observe({date,minute,product="CRF",caption,onLoad}:{date:string;minute:number;product?:string;caption?:string;onLoad?:(p:Preview)=>void}){
  const [data,set]=useState<Preview>();
  const [error,fail]=useState("");
  const [place,pick]=useState("");
  const cb=useRef(onLoad);cb.current=onLoad;
  const cache=useRef(new Map<string,Preview>());
  useEffect(()=>{
    let live=true;
    const key="preview?date="+date+"&minute="+minute+"&product="+product;
    fail("");
    const cached=cache.current.get(key);
    (cached?Promise.resolve(cached):api<Preview>(key)).then(d=>{
      if(!live)return;
      if(cache.current.size>=24)cache.current.delete(cache.current.keys().next().value!);
      cache.current.set(key,d);set(d);cb.current?.(d);
    }).catch(e=>{if(live)fail(e.message)});
    return ()=>{live=false};
  },[date,minute,product]);
  if(error)return <p role="alert">{error}</p>;
  if(!data)return <div className="op-placeholder">读取北京雷达观测…</div>;
  const loading=data.minute!==minute||data.product!==product||data.date!==date;
  return <><Field image={data.image} caption={(!loading&&caption)||data.product+" · "+data.date+" "+clock(data.minute)} preview={data} place={place} pick={pick}/>
    <p>{loading?"读取下一幅观测…":"有效网格 "+pct(data.valid)+"　可用字段 "+data.available.join(" / ")}</p></>
}

export function Monitor({data,select,forecast,admin,home}:{data:boolean;select:(d:string)=>void;forecast:(n:number)=>void;admin:boolean;home:string}){
  const [catalog,set]=useState<Inventory>();
  const [error,fail]=useState("");
  const [loading,busy]=useState(false);
  const [filter,search]=useState("");
  const [product,change]=useState("CRF");
  const [minute,seek]=useState(213);
  const [play,start]=useState(false);
  const [loaded,done]=useState<Preview>();
  function scan(force=false){
    busy(true);fail("");
    api<Inventory>(force?"scan":"inventory",force?{}:undefined).then(set).catch(e=>fail(e.message)).finally(()=>busy(false));
  }
  useEffect(()=>{scan()},[]);
  const day=catalog?.days.find(d=>d.date===home)??catalog?.days[0];
  const frames=day?.slots??[];
  const pos=Math.max(0,frames.indexOf(minute));
  const current=frames[pos];
  useEffect(()=>{
    if(!play||!day||loaded?.date!==day.date||loaded.minute!==current||loaded.product!==product)return;
    const t=setTimeout(()=>{if(pos+1>=frames.length)start(false);else seek(frames[pos+1])},850);
    return ()=>clearTimeout(t);
  },[play,day,loaded,current,product,pos,frames]);
  const cut=10+(current-213)/6;
  return <>
    {error&&<p role="alert">{error}</p>}
    {loading&&<p>正在读取档案索引…</p>}
    {catalog&&day&&(data?<section>
      <div className="op-line"><h2>北京雷达资料 · {catalog.days.length} 天</h2>
        <input placeholder="按日期筛选" value={filter} onChange={e=>search(e.target.value)}/>
        {admin&&<button disabled={loading} onClick={()=>scan(true)}>重新扫描</button>}</div>
      <p>索引于 {stamp(catalog.scanned)}　共 {catalog.days.reduce((s,d)=>s+d.count,0).toLocaleString()} 份文件 · 缺帧按每日首末文件间隔 3 分钟统计，点击日期查看样本。</p>
      <div className="op-table"><table><thead><tr>{["日期（北京时）","文件数","首末观测","缺帧","缺失时点（前 12 个）"].map(t=><th key={t}>{t}</th>)}</tr></thead>
        <tbody>{catalog.days.filter(d=>d.date.includes(filter)).map(d=><tr key={d.date}><td><button onClick={()=>select(d.date)}>{d.date}</button></td><td>{d.count}</td>
          <td>{clock(d.first)}–{clock(d.last)}</td><td>{d.missing}</td><td>{d.gaps.map(clock).join(" ")||"完整"}</td></tr>)}</tbody></table></div>
    </section>:<div className="op-split">
      <section><Observe date={day.date} minute={current} product={product} onLoad={done}/>
        <div className="op-line"><button onClick={()=>start(!play)}>{play?"暂停":"▶ 播放"}</button>
        <button disabled={!pos} onClick={()=>seek(frames[pos-1])}>上一帧</button>
        <input type="range" aria-label="观测时间" min={0} max={frames.length-1} value={pos} onChange={e=>{start(false);seek(frames[+e.target.value])}}/>
        <button disabled={pos===frames.length-1} onClick={()=>seek(frames[pos+1])}>下一帧</button></div>
      </section>
      <section><h2>历史观测</h2><p>独立档案浏览 · 不改变模型起报时刻</p>
        <label>日期<select value={day.date} onChange={e=>{start(false);select(e.target.value)}}>{catalog.days.map(d=><option key={d.date}>{d.date}</option>)}</select></label>
        <label>北京时间<select value={current} onChange={e=>{start(false);seek(+e.target.value)}}>{frames.map(t=><option key={t} value={t}>{clock(t)}</option>)}</select></label>
        <label>雷达产品<select value={product} onChange={e=>change(e.target.value)}>{["CRF","dBZ","KDP","ZDR"].map(k=><option value={k} key={k}>{k} · {k==="CRF"?"组合反射率":"2 km 层"}</option>)}</select></label>
        <p>仅 2025-07-05 03:33 至 04:39 的 6 分钟时点已接入模型。档案播放按已有文件顺序前进，遇缺帧会跳过。</p>
        <button className="primary" disabled={day.date!=="2025-07-05"||!Number.isInteger(cut)||cut<10||cut>21} onClick={()=>forecast(cut)}>按当前时刻起报 →</button>
      </section></div>)}
  </>
}
