"""Authenticated workbench API."""
import json
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Query
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import text

from . import access, beijing as bj
from .operations import TOOLS, STATES
from .remote import RemoteUnavailable
from worker.registry import MODELS

router = APIRouter(prefix="/api/ops")


def service(request: Request):
    return request.app.state.ops


def admin_flag(ops,user):
    with ops.store.connect() as db:
        return bool(db.execute("SELECT admin FROM operators WHERE name=?",(user,)).fetchone()[0])


def admin(ops=Depends(service), user=Depends(access.current)):
    if not admin_flag(ops,user):
        raise HTTPException(403,"仅管理员可执行此操作。")
    return user


class Launch(BaseModel):
    cutoff: int = Field(ge=bj.FIRST,le=bj.LAST)
    model: Literal["MS_DIMNet","SARPolNet","both"]
    force: bool = False


@router.post("/launch")
def launch(data: Launch, ops=Depends(service), user=Depends(access.current)):
    return {"ids":[ops.launch(user,key,data.cutoff,data.force) for key,name in TOOLS.items()
                   if data.model in ("both",name)]}


@router.get("/board")
def board(ops=Depends(service), user=Depends(access.current)):
    ops.flush()
    with ops.engine.connect() as db:
        objects=ops.objects(db)
    return dict(admin=admin_flag(ops,user),objects=objects,jobs=ops.jobs(user),risks=ops.risks(user),
                models=[dict(label=name,version=MODELS[key]["version"],history=MODELS[key]["history"],key=key)
                        for key,name in TOOLS.items()])


@router.get("/result/{job}")
def result(job: str, ops=Depends(service), user=Depends(access.current)):
    with ops.engine.connect() as db:
        raw=db.scalar(text("SELECT payload FROM forecasts WHERE job=:job AND owner=:owner"),dict(job=job,owner=user))
    if not raw:
        raise HTTPException(404,"预报尚未就绪或不可访问。")
    return json.loads(raw)


def remote(ops,payload):
    try:
        return ops.transport.request(payload)
    except RemoteUnavailable as exc:
        raise HTTPException(503,"远端资料或服务不可用，请核对文件与 Worker 版本。") from exc


@router.get("/health")
def health(ops=Depends(service), user=Depends(access.current)):
    return remote(ops,{"operation":"health"})


@router.get("/preview")
def preview(date: str=Query(pattern=r"^\d{4}-\d{2}-\d{2}$"), minute: int=Query(ge=0,lt=1440),
            product: Literal["dBZ","CRF","KDP","ZDR"]="CRF", ops=Depends(service), user=Depends(access.current)):
    data=remote(ops,dict(operation="preview",date=date,minute=minute,product=product))
    if data.get("error"):
        raise HTTPException(422,"该时刻产品缺失或全部无效。可用字段："+", ".join(data["available"]))
    return data


@router.get("/inventory")
def inventory(ops=Depends(service),user=Depends(access.current)):
    with ops.engine.connect() as db:
        data=ops.value(db,"inventory")
    return data or scan(ops,user)


@router.post("/scan")
def scan(ops=Depends(service),user=Depends(admin)):
    try:
        return ops.scan(user)
    except (RemoteUnavailable,ValueError) as exc:
        raise HTTPException(503,"扫描失败，原索引未更新。") from exc


class Review(BaseModel):
    state: int = Field(ge=1,le=3)
    note: str = Field(max_length=200)


@router.post("/risk/{risk}")
def review(risk: str,data: Review,ops=Depends(service),user=Depends(access.current)):
    if data.state==2 and not data.note.strip():
        raise HTTPException(422,"请填写复核意见。")
    with ops.engine.begin() as db:
        updated=db.execute(text("UPDATE risks SET state=:state WHERE id=:id AND owner=:owner AND state=:prior"),
                           dict(state=data.state,id=risk,owner=user,prior=data.state-1))
        if not updated.rowcount:
            raise HTTPException(409,"事件不存在或状态已变化，请刷新。")
        ops.log(db,user,STATES[data.state],risk,data.note.strip())
    return {"ok":True}


@router.get("/risk/{risk}")
def changes(risk: str,ops=Depends(service),user=Depends(access.current)):
    with ops.engine.connect() as db:
        return [dict(r) for r in db.execute(text("""
            SELECT actor,action,note,a.created FROM audit a JOIN risks r ON r.id=a.subject
            WHERE r.id=:id AND r.owner=:owner ORDER BY a.created"""),dict(id=risk,owner=user)).mappings()]


class Rule(BaseModel):
    name: str
    enabled: bool
    radius: float = Field(ge=.5,le=10)
    fraction: float = Field(gt=0,le=1)
    duration: int = Field(ge=1,le=10)


@router.post("/rule")
def rule(data: Rule,ops=Depends(service),user=Depends(admin)):
    with ops.lock, ops.engine.begin() as db:
        obj=ops.objects(db).get(data.name)
        if not obj:
            raise HTTPException(404,"监测对象不存在。")
        obj.update(data.model_dump(exclude={"name"}))
        ops.save(db,data.name,obj)
        ops.log(db,user,"更新监测规则",data.name,data.model_dump_json())
    return {"ok":True}


class Account(BaseModel):
    name: str=Field(min_length=2,max_length=32)
    action: Literal["create","password","disable","enable"]
    password: SecretStr | None=None


@router.get("/users")
def users(ops=Depends(service),user=Depends(admin)):
    with ops.store.connect() as db:
        return [dict(r) for r in db.execute("SELECT name,admin,enabled FROM operators ORDER BY rowid")]


@router.post("/users")
def accounts(data: Account,ops=Depends(service),user=Depends(admin)):
    name=data.name.strip()
    pwd=data.password.get_secret_value() if data.password else ""
    if data.action in ("create","password") and (not 10<=len(pwd)<=128 or not pwd.strip()):
        raise HTTPException(422,"请设置 10–128 位密码。")
    if data.action=="create":
        try:
            access.create_user(ops.store,name,pwd)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
    else:
        with ops.store.connect() as db:
            if name==user and data.action=="disable":
                raise HTTPException(409,"不能禁用当前管理员。")
            if not db.execute("SELECT 1 FROM operators WHERE name=?",(name,)).fetchone():
                raise HTTPException(404,"用户不存在。")
            if data.action=="password":
                salt=secrets.token_bytes(16)
                db.execute("UPDATE operators SET salt=?,digest=? WHERE name=?",(salt,access.derive(pwd,salt),name))
            else:
                db.execute("UPDATE operators SET enabled=? WHERE name=?",(int(data.action=="enable"),name))
            db.execute("DELETE FROM sessions WHERE name=?",(name,))
    with ops.engine.begin() as db:
        ops.log(db,user,{"create":"创建账号","disable":"禁用账号","password":"重置密码","enable":"启用账号"}[data.action],name)
    return {"ok":True}


@router.get("/audit")
def logs(ops=Depends(service),user=Depends(admin)):
    with ops.engine.connect() as db:
        return [dict(r) for r in db.execute(text("SELECT * FROM audit ORDER BY created DESC LIMIT 300")).mappings()]
