"""Beijing replay planning and georeferenced evidence, isolated from live weather."""
import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from shapely import contains_xy, affinity
from shapely.geometry import shape, Point

from worker.beijing import CASE, FIRST, LAST, SINGLE, DUAL, clock
from . import duty
from .llm import local_intent, requested_minutes

FEATURES = json.loads((Path(__file__).parents[1]/"frontend/public/beijing.json").read_text("utf8"))["features"]


def stamp(i):
    return clock(i).strftime("%H:%M")


def locate(text):
    if "大兴段" in text and re.search("G45|大广", text, re.I):
        return "G45 大兴段"
    for name, feature in FEATURES.items():
        if feature["kind"] == "road":
            code, road = name.split()
            if re.search(r"(?<![A-Z0-9])"+code+r"(?!\d)", text.upper()) or road.removesuffix("高速") in text:
                return name
    for name, feature in FEATURES.items():
        if feature["kind"] == "area" and (name in text or name[:-1] in text):
            return name
    xy = re.search(r"(11[5-7]\.\d+)[,，\s]+(39\.\d+|4[01]\.\d+)", text)
    if xy and 115.4 <= float(xy[1]) <= 117.6 and 39.4 <= float(xy[2]) <= 41.1:
        return xy[1]+","+xy[2]
    return None


@lru_cache(maxsize=128)
def region(name, size, radius=2):
    obj = FEATURES.get(name)
    geom = shape(obj["geometry"]) if obj else Point(*map(float,name.split(",")))
    if not obj or obj["kind"] == "road":
        # Local equirectangular approximation in km near 40 N.
        km = affinity.scale(geom,85,111,origin=(0,0))
        geom = affinity.scale(km.buffer(radius),1/85,1/111,origin=(0,0))
    x = 115.4+(np.arange(size)+.5)*2.2/size
    y = 41.1-(np.arange(size)+.5)*1.7/size
    return contains_xy(geom,x[None,:],y[:,None])


def maps(frame):
    size = int(frame["preview"].split(":")[1])
    if size not in (101,256):
        raise ValueError("invalid Beijing grid")
    layers = np.zeros((2,size,size),bool)
    groups = np.array_split(np.arange(size),3)
    for i,y in enumerate(groups):
        for j,x in enumerate(groups):
            z = frame["zones"]["ABC"[i]+str(j+1)]
            for layer,key in zip(layers,("valid","hits")):
                block = duty.unpack(z[key],z["size"]).to_bytes((z["size"]+7)//8,"big")
                layer[np.ix_(y,x)] = np.unpackbits(np.frombuffer(block,np.uint8))[:z["size"]].reshape(len(y),len(x))
    return layers


def geography(result, n, name, settings, previous=None, objects=None):
    frames = [maps(f) for f in result["grid"][:n+1]]
    prior = [maps(f) for f in previous["grid"][1:n+2]] if previous else []
    size = frames[0].shape[-1]
    rows = []
    names = list(objects if objects is not None else FEATURES)
    if name and name not in names:
        names.append(name)
    for key in names:
        config = (objects or {}).get(key,{})
        mask = region(config.get("coord",key),size,config.get("radius",2))
        count = int(mask.sum())
        rates, fractions = [], []
        for valid,high in frames:
            total = int((mask & valid).sum())
            fraction = total/count if count else 0
            fractions.append(fraction)
            rates.append(int((mask & high).sum())/total if fraction >= .8 else None)
        changes = []
        for (valid, high), (old_valid, old_high) in zip(frames, prior):
            common = mask & valid & old_valid
            total = int(common.sum())
            changes.append(dict(old=int((common & old_high).sum())/total,
                                new=int((common & high).sum())/total)
                           if total and total >= .8*count else None)
        runs = duty.spans(rates[1:],config.get("fraction",settings.area_fraction),config.get("duration",settings.duration))
        meta = FEATURES.get(key,{})
        rows.append(dict(name=key,kind=config.get("kind",meta.get("kind","point")),partial=meta.get("partial",False),
                         changes=changes,runs=runs,rates=rates,valid=fractions,
                         peak=max((x for x in rates[1:] if x is not None),default=None)))
    rows.sort(key=lambda r:(r["runs"][0][0] if r["runs"] else 100,-(r["peak"] or 0),r["name"]))
    return rows


def respond(context, task, settings, analyst, text, advanced=False):
    # Keep grid diagnostics separate from the geographic duty record.
    grid_task = {**task, "mark": None, "note": ""}
    answer = duty.respond(context,grid_task,settings,None,text,advanced)
    if "duty" not in answer:
        return answer
    return enrich(answer, task, settings, context.get("duty",{}), analyst, text)


def enrich(answer, task, settings, prior, analyst, text):
    card = answer.get("duty")
    if not card:
        return answer
    ctx = answer["context"]
    result = ctx["result"]
    c = result["cutoff"]
    n = len(card["images"])-1
    name = task.get("place")
    rows = geography(result,n,name,settings,ctx.get("previous"))
    selected = next((x for x in rows if x["name"]==name),None)
    kind = task.get("kind","area")
    candidates = [r for r in rows if r["kind"]==kind and r["runs"]]
    times = [stamp(c+i) for i in range(n+1)]
    prefix = f"北京历史演练 · {times[0]} 起报"
    if selected:
        label = name + ("图内部分路段" if selected["kind"]=="road" else "") + ("约 2 公里范围" if selected["kind"]!="area" else "")
        if selected["runs"]:
            start,end = selected["runs"][0]
            message = f"{label}预计 {times[start]} 至 {times[end]} 持续达到强回波关注条件。"
            card["lead"] = start
        elif None in selected["rates"][1:] or n < settings.duration:
            message = f"{label}资料或时效不足，无法确认持续性。"
        else:
            message = f"{label}未达到连续强回波条件。"
        if selected["peak"] is not None:
            message += "预报可用时点峰值覆盖 " + duty.pct(selected["peak"]) + "。"
    else:
        label = "高速沿线" if kind=="road" else "区内"
        message = "；".join(f'{r["name"]} {times[r["runs"][0][0]]} 起' for r in candidates[:task["k"]])
        message = f"{label}优先复核：{message}。" if message else f"{label}暂无确认的持续强回波，注意缺测区域。"
    message += "仅为回波外推，不能据此确定地面降雨量或道路积水。"
    card["beijing"] = dict(times=times,rows=rows,place=name,kind=kind,last=c==LAST,
                           model="MS_DIMNet" if result["model"]==SINGLE else "SARPolNet")
    geo = card["beijing"]
    marks = dict(prior.get("geo_marks",{}))
    if selected and (task["mark"] or task["note"]):
        old = marks.get(name,{})
        marks[name] = dict(status=task["mark"] or old.get("status","待核实"),
                           note=task["note"] or old.get("note",""),time=times[0])
        message = f'{name} 已记录为{marks[name]["status"]}。' + message
    geo["marks"] = marks
    picks = {k:[r for r in rows if r["kind"]==k and r["runs"]][:task["k"]] for k in ("area","road")}
    ctx["duty"].update(geo_marks=marks, geo_selected=[r["name"] for r in picks.get(kind,[])],kind=kind)
    if selected and selected["changes"] and selected["changes"][0]:
        delta = selected["changes"][0]
        message += f' {times[0]} 共同有效范围内，上轮预报覆盖 {duty.pct(delta["old"])}，本轮观测 {duty.pct(delta["new"])}。'
    card["findings"] = [message]
    facts = {}
    for i,r in enumerate([selected] if selected else candidates[:task["k"]]):
        rates = r["rates"]
        if r["peak"] is not None:
            t = times[rates[1:].index(r["peak"])+1]
            facts[f"place_{i}_peak"] = f'{r["name"]} 预报覆盖峰值 {duty.pct(r["peak"])}，首次出现于 {t}。'
        if n>1 and None not in rates[1:]:
            facts[f"place_{i}_trend"] = f'{r["name"]} 达阈覆盖从 {times[1]} 的 {duty.pct(rates[1])} 变为 {times[-1]} 的 {duty.pct(rates[-1])}。'
    if facts and getattr(analyst,"client",None) and not (task["mark"] or task["draft"]):
        choice = analyst.select(facts,text)
        if choice and choice.evidence_ids and all(k in facts for k in choice.evidence_ids):
            card["findings"].extend(facts[k] for k in choice.evidence_ids[:2])
            answer["llm"] = True
    if not task.get("zones"):
        answer["reply"] = "\n".join(card["findings"])
    else:
        card["findings"].append("网格诊断见下方模型复核。")

    ctx["duty"]["place"] = name
    if card["draft"]:
        lines = [prefix+"（2025-07-05，跨域未校准）",geo["model"]+" · 预报至 "+times[-1],message]
        for k,label in (("area","行政区"),("road","高速已收录路段")):
            lines.append(label+"优先复核："+("；".join(
                f'{r["name"]} {times[r["runs"][0][0]]}–{times[r["runs"][0][1]]}，峰值 {duty.pct(r["peak"])}'
                for r in picks[k]) or "无确认项"))
        lines.append("资料不足："+("、".join(r["name"] for r in rows if None in r["rates"][1:]) or "无"))
        lines.extend(f'{k} · {m["time"]} {m["status"]} {m["note"]}' for k,m in marks.items())
        lines.append("来源任务 "+card["job"])
        card["draft"] = ctx["duty"]["draft"] = answer["reply"] = "\n".join(lines)
    return answer


def plan(text, context, settings, analyst):
    query = text.partition("备注")[0]
    intent = local_intent(query)
    current = context.get("cutoff")
    if re.search(r"CIKM|NJU|KNMI|南京|上海|天津|广州|深圳|杭州|泰州",query,re.I):
        return {"reply":"此工作台仅支持北京 BJXCN 演练，请指定北京区名、图层内高速或经纬度。"}
    if re.search("明天|后天|实时天气|路面积水深度",query):
        return {"reply":"当前仅提供 2025 年 7 月 5 日北京历史雷达演练，无法查询实时天气或积水深度。"}
    if intent.action in ("status","list_cases"):
        return {"reply":f"北京 BJXCN · 2025-07-05 {stamp(current or FIRST)}（北京时间） · 可起报 03:33 至 04:39，间隔 6 分钟。"}
    model = intent.model or context.get("model",DUAL)
    cutoff = current or FIRST
    jump = re.search(r"(?:跳转到|起报于|从)\s*(\d{1,2}):(\d\d)",query)
    if jump:
        cutoff = next((i for i in range(FIRST,LAST+1) if stamp(i)==f"{int(jump[1]):02}:{jump[2]}"),0)
    elif intent.action == "advance" and current:
        cutoff += 1
    if not FIRST <= cutoff <= LAST:
        return {"reply":"演练可起报时刻为 03:33 至 04:39，每 6 分钟一步，未改变时钟。"}
    if re.search(r"(?<![A-Z0-9])G45(?![0-9])",query,re.I) and not re.search("京承|大兴段",query):
        return {"reply":"G45 已分开统计。请选择京承高速或 G45 大兴段。"}
    place = locate(query)
    if not place and re.search(r"高速|[Gg]\d+|机场|地铁|街道|京哈|京沪",query) and not re.search("哪些|全部|各条|所有|高速沿线",query):
        return {"reply":"暂未识别该地点。请用北京区名、图层内高速名称或经纬度（例如 116.40,39.90）。"}
    if not place and re.search(r"\d+\.\d+[,，\s]+\d+\.\d+",query):
        return {"reply":"坐标超出雷达范围或格式不符，请输入经度、纬度，例如 116.40,39.90。"}
    if not place and not re.search("哪些|全市|全部|各条",query) and (intent.action=="advance" or intent.model or re.search("这里|那里|该区|这条|该路|刚才的地方|交班",query)):
        place = context.get("duty",{}).get("place")
    prior = context.get("duty",{})
    nth = re.search(r"第([一二两三四五六七八九1-9])(?:个|名|位)", query)
    if nth and not place:
        idx = duty.number(nth[1])-1
        if idx >= len(prior.get("geo_selected",[])):
            return {"reply":"上轮地理复核清单中没有这个名次，请直接指定行政区或高速名称。"}
        place = prior["geo_selected"][idx]
        text = text.replace(nth[0], "")
    mark = next((v for v in ("待核实","已查看") if v in query and not re.search("哪些|是否|吗|？",query)),None)
    note = text.partition("备注")[2].lstrip(" ：:")[:200]
    if mark or note:
        if not place:
            return {"reply":"请指定需要标记的行政区或路段。"}
        text = "值班 "+text.partition("备注")[0].replace(mark or "标记","")
    safe = re.sub(r"\bG\d+\b|[gG]\d+", "",text)
    task = duty.request(safe,context)
    if not task and context.get("duty") and not place and intent.action=="help" and hasattr(analyst,"plan_duty"):
        task = analyst.plan_duty(text,context["duty"])
    task = task or duty.request("值班 "+safe,context)
    if task.get("error"):
        return {"reply":task["error"]}
    if not current and not requested_minutes(query):
        task["minutes"]=60
    kind = "road" if re.search("高速|路段",query) else "area"
    if not place and not re.search("全市|行政区|区域|高速|路段",query):
        kind = prior.get("kind","area")
    task.update(place=place,kind=FEATURES.get(place,{}).get("kind",kind),mark=mark,note=note)
    if current==cutoff and context["model"]==model:
        return respond(context,task,settings,analyst,text)
    if task["confirm"] or task["mark"] or task["note"]:
        return {"reply":"请先完成当前时刻的起报，再标记或确认交班。"}
    return {"plan":{"model":model,"case_id":CASE,"cutoff":cutoff,"task":task,
                    "threshold_dbz":settings.threshold_dbz,
                    "restart":not current or model!=context.get("model") or cutoff!=current+1}}
