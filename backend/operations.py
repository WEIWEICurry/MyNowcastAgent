"""Operational records, independent of the local authentication and graph databases."""
import json
import re
from threading import RLock
from time import time
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from . import beijing as bj
from .store import encode
from worker.registry import MODELS

BRIDGES = {
    "八达岭大桥":"116.01479,40.34561", "南口二号桥":"116.12033,40.25463",
    "西二旗桥":"116.29746,40.05459", "宛平桥":"116.21876,39.84415",
    "北石槽桥":"116.5252,40.2376", "密云桥":"116.82761,40.3439",
}
TOOLS = {bj.SINGLE:"MS_DIMNet", bj.DUAL:"SARPolNet"}
STATES = ["待核实","已查看","已复核","已归档"]


class Operations:
    def __init__(self, store, settings, transport):
        self.store, self.settings, self.transport = store, settings, transport
        url = settings.ops_url or URL.create("sqlite",database=str(store.path.with_name("operations.sqlite3")))
        self.engine = create_engine(url,pool_pre_ping=True,hide_parameters=True)
        self.lock = RLock()
        with self.engine.begin() as db:
            for ddl in [
                "forecasts (job VARCHAR(32) PRIMARY KEY, owner VARCHAR(64), chat VARCHAR(32), model VARCHAR(48), cutoff INT, created DOUBLE, elapsed DOUBLE, version VARCHAR(120), threshold DOUBLE, payload MEDIUMTEXT)",
                "risks (id VARCHAR(32) PRIMARY KEY, owner VARCHAR(64), job VARCHAR(32), place VARCHAR(80), state INT, severity INT, created DOUBLE, evidence TEXT, UNIQUE(job,place))",
                "audit (id VARCHAR(32) PRIMARY KEY, actor VARCHAR(64), action VARCHAR(100), subject VARCHAR(160), note TEXT, created DOUBLE)",
                "registry (item VARCHAR(100) PRIMARY KEY, payload MEDIUMTEXT)",
            ]:
                db.execute(text("CREATE TABLE IF NOT EXISTS "+ddl))
            for name,kind in [(k,v["kind"]) for k,v in bj.FEATURES.items()]+[(b,"bridge") for b in BRIDGES]:
                if not self.value(db,name):
                    self.save(db,name,dict(kind=kind,coord=BRIDGES.get(name,name),enabled=True,radius=2,
                                           fraction=settings.area_fraction,duration=settings.duration,
                                           partial=bj.FEATURES.get(name,{}).get("partial",False)))

    @staticmethod
    def value(db,item):
        raw = db.scalar(text("SELECT payload FROM registry WHERE item=:item"),dict(item=item))
        return json.loads(raw) if raw else None

    @staticmethod
    def save(db,item,value):
        args = dict(item=item,payload=encode(value))
        db.execute(text("DELETE FROM registry WHERE item=:item"),args)
        db.execute(text("INSERT INTO registry VALUES (:item,:payload)"),args)

    @staticmethod
    def log(db,actor,action,subject="",note=""):
        db.execute(text("INSERT INTO audit VALUES (:id,:actor,:action,:subject,:note,:created)"),
                   dict(id=uuid4().hex,actor=actor,action=action,subject=subject,note=note,created=time()))

    @staticmethod
    def objects(db):
        return {k:json.loads(v) for k,v in db.execute(text("SELECT item,payload FROM registry WHERE item!='inventory' ORDER BY item"))}

    def flush(self):
        with self.lock, self.store.connect() as local:
            for row in local.execute("SELECT * FROM forecast_queue ORDER BY rowid LIMIT 10").fetchall():
                with self.engine.begin() as db:
                    if not db.scalar(text("SELECT 1 FROM forecasts WHERE job=:job"), dict(job=row["job"])):
                        self.publish(db,row["job"],row["owner"],json.loads(row["payload"]))
                local.execute("DELETE FROM forecast_queue WHERE job=?", (row["job"],))

    def publish(self,db,job,owner,data):
        result = data["result"]
        config = {k:v for k,v in self.objects(db).items() if v["enabled"]}
        rows = bj.geography(result,10,None,self.settings,objects=config)
        times = [bj.stamp(result["cutoff"]+i) for i in range(11)]
        for r in rows:
            r["rule"] = config[r["name"]]
            if not r["runs"]:
                continue
            a,b = r["runs"][0]
            peak = r["peak"]
            severity = 3 if peak>=.3 else 2 if peak>=.1 else 1
            evidence = dict(**r,start=times[a],end=times[b],threshold=result["threshold"],
                            model=TOOLS[result["model"]],issue=times[0],version=result["version"])
            risk_id = uuid4().hex
            db.execute(text("INSERT INTO risks VALUES (:id,:owner,:job,:place,0,:level,:created,:evidence)"),
                       dict(id=risk_id,owner=owner,job=job,place=r["name"],level=severity,
                            created=data["created"],evidence=encode(evidence)))
            self.log(db,owner,"生成提示",risk_id,r["name"])
        payload = dict(rows=rows,times=times,images=[f["preview"] for f in result["grid"]],
                       findings=data["findings"],model=TOOLS[result["model"]])
        db.execute(text("INSERT INTO forecasts VALUES (:job,:owner,:chat,:model,:cutoff,:created,:elapsed,:version,:threshold,:payload)"),
                   dict(job=job,owner=owner,chat=data["chat"],model=result["model"],cutoff=result["cutoff"],
                        created=data["created"],elapsed=result["elapsed_seconds"],version=result["version"],
                        threshold=result["threshold"],payload=encode(payload)))
        self.log(db,owner,"预报完成",job,TOOLS[result["model"]]+" "+times[0])

    def jobs(self,owner):
        with self.engine.connect() as db:
            jobs = [dict(r,status="完成") for r in db.execute(text(
                "SELECT job,chat,model,cutoff,elapsed,version,created,threshold FROM forecasts WHERE owner=:owner ORDER BY created DESC"),
                dict(owner=owner)).mappings()]
        seen = {j["job"] for j in jobs}
        with self.store.connect() as db:
            pending = db.execute("""
                SELECT t.id AS job,t.conversation AS chat,t.phase,t.created,t.work,
                  (SELECT json_extract(payload,'$.failed') FROM events WHERE turn=t.id AND kind='assistant' LIMIT 1) AS failed
                FROM turns t JOIN conversations c ON c.id=t.conversation
                WHERE c.owner=? AND json_extract(t.work,'$.case_id')='BJX-0705' ORDER BY t.created DESC
            """,(owner,)).fetchall()
        with self.store.connect() as db:
            chats = {r[0] for r in db.execute("SELECT id FROM conversations WHERE owner=?", (owner,))}
        for row in pending:
            w = json.loads(row["work"])
            if row["job"] in seen or w.get("source") or (row["phase"]=="done" and not row["failed"]):
                continue
            jobs.append(dict(job=row["job"],chat=row["chat"],model=w["model"],cutoff=w["cutoff"],
                             version=MODELS[w["model"]]["version"],threshold=w["threshold_dbz"],created=row["created"],
                             status="失败" if row["failed"] else "重连中" if w.get("progress")=="reconnecting" else "执行中"))
        for j in jobs:
            j.update(hasChat=j["chat"] in chats,label=TOOLS[j["model"]],issue=bj.stamp(j["cutoff"]))
        return sorted(jobs,key=lambda r:-r["created"])

    def match(self,owner,model,cutoff):
        return next((j for j in self.jobs(owner) if j["model"]==model and j["cutoff"]==cutoff
                     and j["status"]!="失败" and j["threshold"]==self.settings.threshold_dbz
                     and j["version"]==MODELS[model]["version"]),None)

    def reuse(self,turn,work):
        owner = self.store.owner(turn["conversation"])
        if not owner or work.get("force"):
            return None
        self.flush()
        for job in self.jobs(owner):
            if (job["created"]<turn["created"] and job["model"]==work["model"] and job["cutoff"]==work["cutoff"]
                and job["status"]!="失败" and job["threshold"]==work["threshold_dbz"]
                and job["version"]==MODELS[work["model"]]["version"]):
                return job["job"]

    def launch(self,owner,model,cutoff,force=False):
        with self.lock:
            self.flush()
            found = self.match(owner,model,cutoff)
            if found and (not force or found["status"]!="完成"):
                return found["job"]
            chat,job = uuid4().hex,uuid4().hex
            prompt = f"用 {TOOLS[model]} 从 {bj.stamp(cutoff)} 开始北京值班，未来一小时优先复核 3 个区域"
            plan = bj.plan(prompt,{},self.settings,None)["plan"]
            plan["force"] = force
            with self.store.connect() as db:
                db.execute("INSERT INTO conversations (id,context,owner,title) VALUES (?,?,?,?)",
                           (chat,encode(dict(mode="beijing")),owner,TOOLS[model]+" · "+bj.stamp(cutoff)+" 起报"))
                db.execute("INSERT INTO turns (id,conversation,text,phase,created,work) VALUES (?,?,?,'submit',?,?)",
                           (job,chat,prompt,time(),encode(plan)))
                self.store._event(db,chat,job,"user",{"text":prompt})
            with self.engine.begin() as db:
                self.log(db,owner,"提交预报",job,prompt)
            return job

    def risks(self,owner):
        with self.engine.connect() as db:
            rows = db.execute(text("SELECT * FROM risks WHERE owner=:owner ORDER BY created DESC,severity DESC,place"),
                              dict(owner=owner)).mappings()
            return [dict(r,evidence=json.loads(r["evidence"])) for r in rows]

    def scan(self,owner):
        result = self.transport.request({"operation":"inventory"})
        if not result.get("days"):
            raise ValueError("empty inventory")
        result["scanned"]=time()
        with self.engine.begin() as db:
            self.save(db,"inventory",result)
            self.log(db,owner,"索引雷达资料","BJXCN",str(len(result["days"]))+" 天")
        return result

    def answer(self,turn,analyst=None):
        query = turn["text"]
        if re.search("备注|推进一帧|跳转到|开始值班",query):
            return None
        if re.search("未来|接下来",query) and "预警" in query and "事件" not in query:
            return None
        if re.search("资料完整|数据是否完整|数据.*齐全|缺了几帧",query):
            query += " 雷达资料"
        if re.search("上一轮预报结果|上次预报结果",query):
            query += " 历史预报"
        if not re.search("预警|风险事件|风险提示.*[条数]|待办|待复核事件|历史预报|预报任务|数据完整|雷达资料|雷达数据|缺帧|路网清单|监测对象|业务交班|模型状态",query):
            if not hasattr(analyst,"business_intent") or not re.search("查询|统计|清点|记录|归档|几条|业务|运行状态|哪些桥|多少路段",query):
                return None
            tool = analyst.business_intent(query)
            if tool=="其他":
                return None
            query += " "+tool
        owner = self.store.owner(turn["conversation"])
        if not owner:
            return None
        self.flush()
        if re.search("雷达资料|数据完整|雷达数据|缺帧",query):
            with self.engine.connect() as db:
                archive = self.value(db,"inventory")
            if not archive:
                archive = self.scan(owner)
            days = archive["days"]
            date = re.search(r"\d{4}-\d\d-\d\d",query)
            if date:
                days = [d for d in days if d["date"]==date[0]]
            return f'BJXCN 索引共 {len(days)} 天、{sum(d["count"] for d in days)} 份文件。每日首末文件之间按 3 分钟检查，共缺 {sum(d["missing"] for d in days)} 个时点。'
        if re.search("路网清单|监测对象",query):
            with self.engine.connect() as db:
                return "已启用监测对象："+ "、".join(k for k,v in self.objects(db).items() if v["enabled"])
        if "模型状态" in query:
            info = self.transport.request({"operation":"health"})
            return "服务检查："+"、".join(v+(" 可用" if info["model_available"].get(k) else " 配置待核对") for k,v in TOOLS.items())
        jobs = self.jobs(owner)
        if re.search("上一轮预报结果|上次预报结果",query):
            completed = [j for j in jobs if j["status"]=="完成"]
            current = self.store.context(turn["conversation"]).get("job_id")
            if current:
                active = next((j for j in completed if j["job"]==current),None)
                if active:
                    completed = [j for j in completed if j["model"]==active["model"] and j["cutoff"]==active["cutoff"]-1]
            if not completed:
                return "没有可查的上一轮起报结果。"
            j = completed[0]
            with self.engine.connect() as db:
                payload = db.scalar(text("SELECT payload FROM forecasts WHERE job=:job AND owner=:owner"),
                                    dict(job=j["job"],owner=owner))
            return f'{j["label"]} · {j["issue"]} 起报 · {j["job"][:8]}\n'+"\n".join(json.loads(payload)["findings"])
        if re.search("历史预报|预报任务",query):
            return "最近预报任务："+("；".join(j["label"]+" "+j["issue"]+" "+j["status"]+" · "+j["job"][:8] for j in jobs[:5]) or "暂无记录")
        rows = self.risks(owner)
        place = next((k for k in BRIDGES if k in query),None) or bj.locate(query)
        if place:
            rows = [r for r in rows if r["place"]==place]
        if "今天" in query:
            from datetime import datetime
            today = datetime.now(bj.clock(10).tzinfo).date()
            rows = [r for r in rows if datetime.fromtimestamp(r["created"],bj.clock(10).tzinfo).date()==today]
        if re.search("已归档|已复核|已查看",query):
            rows = [r for r in rows if STATES[r["state"]] in query]
        elif "待核实" in query:
            rows = [r for r in rows if r["state"]==0]
        elif re.search("待办|交班|待复核",query):
            rows = [r for r in rows if r["state"]<2]
        if "业务交班" in query:
            high = sum(r["severity"]==3 for r in rows)
            return f"北京历史演练 · 跨任务交班草稿\n预报任务 {len(jobs)} 次，待复核 {len(rows)} 条，高关注 {high} 条。\n"+"\n".join(
                f'{r["place"]} · {r["evidence"]["model"]} {r["evidence"]["issue"]} 起报 · {STATES[r["state"]]} · 任务 {r["job"][:8]}'
                for r in rows[:12])+"\n请在风险预警页核对完整清单及现场记录。"
        return f"北京历史演练 · 符合条件的风险事件共 {len(rows)} 条（按起报任务和对象统计）。\n"+"\n".join(
            f'{r["place"]} · {r["evidence"]["model"]} {r["evidence"]["issue"]} 起报，关注 {r["evidence"]["start"]}–{r["evidence"]["end"]} · {STATES[r["state"]]}' for r in rows[:8])
