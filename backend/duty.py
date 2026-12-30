"""Replay-only traffic duty tools. Unreleased observations never enter the tool input."""
import base64
import re
import zlib

from .llm import requested_minutes

ZONES = [a + b for a in "ABC" for b in "123"]
DIGITS = {w: i for i, w in enumerate("零一二三四五六七八九")} | {"两": 2}
ZONE = r"(?<![a-zA-Z0-9])([ABC][123])(?!\d)"


def number(token):
    return int(token) if token.isdecimal() else DIGITS[token]


def request(text, context):
    prior = context.get("duty", {})
    query = text.split("备注", 1)[0]
    zone = re.search(ZONE, query, re.I)
    amount = re.search(r"(?:名额(?:改为|为)?|看|给|选|前|排序取|只要|取|关注|top)\s*([0-9]+|[一二两三四五六七八九])", query, re.I)
    if not amount:
        amount = re.search(r"([0-9]+|[一二两三四五六七八九])\s*个(?:区域|网格|名额|点位|重点区)", query)
    nth = re.search(r"第\s*([一二两三四五六七八九1-9])\s*(?:个|名|位)", query)
    frame = re.search(r"第\s*(\d+)\s*帧", query)
    minutes = requested_minutes(query)
    command = re.search(r"值班|优先|复核清单|责任区|名额|交班|先查|重点区|先看|网格|分区|清单|排查|待核实|已查看", query)
    more = re.search(r"(?:再|多)(?:给|看|加|增加)(?:我)?一[个项]", query)
    if not (command or zone or (prior and (amount or nth or minutes or more or frame or
            re.search(r"推进|实况|核查|复核|上一轮|上轮|变化|为什么|怎么变|刚才|谁|前进|下一帧", query)))):
        return None
    k = prior.get("k", 2)
    if more:
        k += 1
    elif amount and not re.match(r"\s*(分钟|小时|帧)", query[amount.end():]):
        k = number(amount[1])
    if not 1 <= k <= 9:
        return {"error": "模拟责任区共 9 个，请指定 1 到 9 个名额。"}
    if re.search(r"(?<![A-Za-z0-9])(?:[A-C][04-9]|[D-Z][1-9])(?!\d)", query) and not zone and not re.search("Work2|WORK2", query):
        return {"error": "模拟网格仅支持 A1 至 C3，请核对区域编号。"}
    if "视频" in query or "摄像头" in query:
        return {"error": "当前没有视频点位台账。可以按九个模拟分区生成复核清单。"}
    selected = zone[1].upper() if zone else None
    if nth:
        old = prior.get("selected", [])
        idx = number(nth[1]) - 1
        if idx >= len(old):
            return {"error": "上份清单中没有这个名次，请指定网格编号。"}
        selected = old[idx]
    mark = next((x for x in ("待核实", "已查看") if x in query), None)
    if re.search("哪些|有什么|还有|是否|吗|？", query):
        mark = None
    if (mark or "备注" in text) and not selected:
        return {"error": "请指定需要标记的网格，例如 A1 待核实。"}
    return {
        "minutes": minutes or prior.get("minutes", 30), "k": k, "focus": selected,
        "target": int(frame[1]) if frame else None, "mark": mark,
        "note": text.partition("备注")[2].lstrip(" ：:")[:200],
        "draft": "交班" in query, "confirm": query.strip() == "确认交班",
    }


def unpack(value, size):
    try:
        stream = zlib.decompressobj()
        raw = stream.decompress(base64.b64decode(value, validate=True), (size + 7) // 8 + 1)
    except zlib.error as exc:
        raise ValueError("invalid zone data") from exc
    if not stream.eof or len(raw) != (size + 7) // 8:
        raise ValueError("invalid zone length")
    return int.from_bytes(raw, "big")


def pixels(zone):
    size = zone["size"]
    if not 1 <= size <= 8192:
        raise ValueError("invalid zone size")
    valid, hits = (unpack(zone[key], size) for key in ("valid", "hits"))
    if hits & ~valid or valid.bit_count() > size:
        raise ValueError("invalid zone counts")
    return valid, hits


def sample(zone, threshold, other=None):
    valid, hits = pixels(zone)
    if other:
        if other["size"] != zone["size"]:
            raise ValueError("different grid")
        valid &= pixels(other)[0]
    count = valid.bit_count()
    high = (valid & hits).bit_count() if threshold is not None else None
    rate = high / count if high is not None and count >= .8 * zone["size"] else None
    return {"valid": count, "hits": high, "rate": rate}


def spans(values, area, duration):
    start = None
    runs = []
    for i, value in enumerate([*values, None], 1):
        if value is not None and value >= area:
            if start is None:
                start = i
        elif start is not None:
            if i - start >= duration:
                runs.append([start, i - 1])
            start = None
    return runs


def rank(result, task, settings):
    grid = result["grid"]
    if len(grid) != result["horizon"] + 1:
        raise ValueError("grid horizon mismatch")
    limit = min(task["minutes"] // 6, result["horizon"])
    rows = []
    for name in ZONES:
        series = [sample(f["zones"][name], result["threshold"]) for f in grid[:limit+1]]
        rates = [v["rate"] for v in series[1:]]
        runs = spans(rates, settings.area_fraction, settings.duration)
        peak = max((v for v in rates if v is not None), default=None)
        incomplete = None in rates or len(rates) < settings.duration
        rows.append(dict(name=name, series=series, peak=peak, runs=runs, incomplete=incomplete))
    rows.sort(key=lambda r: (r["runs"][0][0] if r["runs"] else 99, -(r["peak"] or 0), r["name"]))
    for i, row in enumerate(rows):
        row["status"] = ("优先" if i < task["k"] else "名额外") if row["runs"] else (
            "待核查" if row["incomplete"] else "未达标")
    return rows


def compare(previous, current, name, lead):
    # lead=0 verifies the last +1 forecast. Positive leads compare identical target times.
    if not previous or previous["threshold"] != current["threshold"] or lead+1 > previous["horizon"]:
        return None
    a = previous["grid"][lead+1]["zones"][name]
    b = current["grid"][lead]["zones"][name]
    old, new = (sample(x, current["threshold"], y) for x, y in ((a, b), (b, a)))
    if old["rate"] is None or new["rate"] is None:
        return None
    return {"old": old["rate"], "new": new["rate"], "valid": new["valid"]}


def pct(value):
    return "缺测" if value is None else f"{value:.2%}"


def brief(row):
    if not row["runs"]:
        return f'{row["name"]} {row["status"]}，峰值覆盖 {pct(row["peak"])}'
    start, end = row["runs"][0]
    return f'{row["name"]} 首段 +{start*6} 至 +{end*6} 分钟，峰值覆盖 {pct(row["peak"])}'


def render(context, task, settings, previous=None, prior=None):
    result = context["result"]
    c = result["cutoff"]
    prior = prior or {}
    if not result.get("grid"):
        return {"reply": "该次起报缺少分区证据，请更新远程 Worker 后重新开始回放。", "llm": False}
    if task["confirm"]:
        if not prior.get("draft"):
            return {"reply": "请先生成最新交班稿并核对内容。", "llm": False}
        draft = prior["draft"]
        return {"reply": "已确认交班，快照保存在本次会话。\n\n" + draft,
                "handover": draft, "context": {**context, "duty": {**prior, "draft": None}}, "llm": False}
    rows = rank(result, task, settings)
    n = len(rows[0]["series"]) - 1
    selected = [r["name"] for r in rows if r["status"] == "优先"]
    focus = task["focus"] or rows[0]["name"]
    marks = dict(prior.get("marks", {}))
    if task["mark"] or task["note"]:
        old = marks.get(focus, {})
        marks[focus] = {"status": task["mark"] or old.get("status", "待核实"),
                        "note": task["note"] or old.get("note", ""), "cutoff": c}
    baseline = context.get("baseline", {})
    before = baseline.get("selected", [])
    changed_filter = baseline and (task["minutes"], task["k"]) != (baseline["minutes"], baseline["k"])
    same_filter = []
    if changed_filter and previous:
        same_filter = [r["name"] for r in rank(previous, task, settings) if r["status"] == "优先"]
    for row in rows:
        name = row["name"]
        row["changes"] = [compare(previous, result, name, lead) for lead in range(n+1)]
        if baseline and (name in before or name in selected):
            row["delta"] = ("持续" if name in before else "新增") if name in selected else "退出"
            if changed_filter and previous and (name in before) != (name in same_filter):
                row["delta"] += "（筛选有影响）"
    target = task["target"]
    lead = target - c if target is not None else n
    item = next(r for r in rows if r["name"] == focus)
    lines = ["优先复核 " + "、".join(selected) if selected else "当前没有可确认的优先项，请检查未达标与缺测区域。"]
    if changed_filter:
        lines.append(f'上轮条件为 {baseline["minutes"]} 分钟、{baseline["k"]} 个名额。'
                     f'按本轮条件重排上轮预报，优先区为 {"、".join(same_filter) or "空"}。')
    if baseline:
        for r in rows:
            if r.get("delta","").startswith("退出"):
                reason = {"待核查":"证据不足","未达标":"未满足连续条件","名额外":"仍达标，排在名额外"}
                lines.append(f'{r["name"]} 退出优先清单，{reason[r["status"]]}。')
    if task["minutes"] > 60:
        lines.append("仅有未来 60 分钟预报，超出部分无数据。")
    if n < settings.duration:
        lines.append("所选时段不足以判断连续性。")
    if task["focus"] or selected:
        lines.append(brief(item) + "。")
    common = item["changes"][1:min(n, baseline.get("minutes", 0)//6 - 1)+1] if baseline else []
    if common and all(common) and len(common) >= settings.duration:
        old, new = (bool(spans([pair[key] for pair in common], settings.area_fraction, settings.duration))
                    for key in ("old", "new"))
        if old != new:
            lines.append(f'{focus} 在共同目标第 {c+1} 至 {c+len(common)} 帧的预报由'
                         + ("达标修订为未达标。" if old else "未达标修订为达标。"))
    if item["status"] == "未达标" and item["peak"] is not None:
        hits = [f"+{i*6}" for i,p in enumerate(item["series"][1:],1)
                if p["rate"] is not None and p["rate"] >= settings.area_fraction]
        lines.append(f'{focus} 仅在 {"、".join(hits)} 分钟达到面积门槛，连续性不足。'
                     if hits else f"{focus} 在所选时段各时点均未达到面积门槛。")
    if item["status"] == "名额外" and selected:
        boundary = rows[len(selected)-1]
        lines.append(f'排序先比较起始时点，再比较峰值覆盖及编号。末位入选为 {brief(boundary)}。')
    check = item["changes"][0]
    if check:
        lines.append(f'{focus} 第 {c} 帧上轮预报 {pct(check["old"])}，实况 {pct(check["new"])}，'
                     f'预报减实况 {(check["old"]-check["new"])*100:+.2f} 个百分点。')
    if 0 < lead <= n:
        change = item["changes"][lead]
        if change:
            lines.append(f'{focus} 目标第 {c+lead} 帧预报修订 {pct(change["old"])} → {pct(change["new"])}。')
        elif target:
            lines.append(f'{focus} 第 {target} 帧预报 {pct(item["series"][lead]["rate"])}，暂无可比预报。')
    if target is not None:
        if target > c:
            lines.append(f"第 {target} 帧实况尚未到达。" + ("该目标超出当前时段。" if lead > n else ""))
        else:
            obs = context["zone_obs"].get(str(target))
            lines.append(f'{focus} 第 {target} 帧实况 {pct(obs[focus])}。' if obs else "该帧无分区实况记录。")
    if previous is None and re.search("上轮|上一轮|上次|两轮", task.get("query", "")):
        lines.append("暂无上一轮分区预报，需推进观测后才能核对。")
    if previous and previous["threshold"] != result["threshold"]:
        lines.append("阈值已变更，无法直接比较两轮覆盖率。")
    draft = None
    if task["draft"]:
        draft = "\n".join([
            f'交通防汛演练 · {result["case_id"]} · 第 {c} 帧 · 未来 {n*6} 分钟 · {result["version"]}',
            "预报：" + ("；".join(brief(r) for r in rows if r["name"] in selected) or "无确认优先项"),
            "当前观测覆盖：" + "、".join(f'{r["name"]} {pct(r["series"][0]["rate"])}' for r in rows),
            "清单变化：" + ("、".join(r["name"]+r["delta"] for r in rows if r.get("delta")) or "首轮或无变化"),
            "证据不足：" + ("、".join(r["name"] for r in rows if r["incomplete"]) or "无"),
            "人工记录：" + ("；".join(f'{z} 第 {m["cutoff"]} 帧 {m["status"]} {m["note"]}' for z,m in marks.items()) or "暂无"),
            "来源任务 " + context["job_id"],
        ])
    state = {"selected": selected, "minutes": task["minutes"], "k": task["k"], "marks": marks, "draft": draft}
    card = {
        **state, "rows": rows, "focus": focus, "lead": lead if 0 <= lead <= n else n,
        "images": [frame["preview"] for frame in result["grid"][:n+1]],
        "rule": "grid-v1", "area": settings.area_fraction, "duration": settings.duration, "job": context["job_id"],
        "previousJob": context.get("previous_job"),
        **{key: result[key] for key in ("case_id", "cutoff", "unit", "version", "threshold")},
    }
    return {"reply": "\n".join(lines), "duty": card, "llm": False, "context": {**context, "duty": state}}

def respond(context, task, settings, analyst, text, advanced=False):
    prior = context.get("duty")
    if advanced and prior:
        context = {**context, "baseline": {key: prior[key] for key in ("minutes", "k", "selected")}}
    answer = render(context, {**task, "query": text}, settings, context.get("previous"), prior)
    card = answer.get("duty")
    if not card or task["draft"] or task["mark"] or not getattr(analyst, "client", None):
        return answer
    facts = {}
    for row in card["rows"]:
        name = row["name"]
        if name != card["focus"] and (task["focus"] or name not in card["selected"]):
            continue
        rates = [x["rate"] for x in row["series"][1:]]
        if len(rates) >= 2 and None not in rates:
            facts[name+"_trend"] = f"{name} 覆盖从 +6 分钟的 {pct(rates[0])} 变为 +{6*len(rates)} 分钟的 {pct(rates[-1])}。"
        if row["runs"]:
            confirmed = row["runs"][0][0] + settings.duration - 1
            facts[name+"_duration"] = f"{name} 在 +{6*confirmed} 分钟满足连续时点要求。"
    if facts:
        for _ in range(2):
            choice = analyst.select(facts, text)
            if choice and choice.evidence_ids and all(k in facts for k in choice.evidence_ids):
                card["references"] = [{"id": k, "fact": facts[k]} for k in choice.evidence_ids[:2]]
                answer["llm"] = True
                break
    return answer
