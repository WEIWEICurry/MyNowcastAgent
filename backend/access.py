"""Local operator accounts and revocable sessions for a loopback deployment."""
from uuid import UUID
from getpass import getpass
import hashlib
import re
import secrets
from time import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, SecretStr

router = APIRouter(prefix="/api/auth")
COOKIE = "nowcast_session"
LIFETIME = 12 * 3600


class Credentials(BaseModel):
    username: str
    password: SecretStr


class Setup(Credentials):
    legacy: list[UUID] = []


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64*1024**2)


def create_user(store, name, password, *, first=False, legacy=()):
    if not re.fullmatch(r"[\w.-]{2,32}", name) or not 10 <= len(password) <= 128 or not password.strip():
        raise ValueError("账号需为 2–32 个中文、字母、数字或 . _ -，密码需为 10–128 个字符。")
    salt = secrets.token_bytes(16)
    digest = derive(password, salt)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        exists = db.execute("SELECT 1 FROM operators LIMIT 1").fetchone()
        if first and exists:
            raise ValueError("已完成初始化，请刷新后登录。")
        if db.execute("SELECT 1 FROM operators WHERE name=?", (name,)).fetchone():
            raise ValueError("账号已存在。")
        db.execute("INSERT INTO operators(name,salt,digest) VALUES (?,?,?)", (name,salt,digest))
        if not exists:
            db.execute("UPDATE operators SET admin=1 WHERE name=?", (name,))
            db.executemany("UPDATE conversations SET owner=? WHERE id=? AND owner IS NULL",
                           [(name, chat.hex) for chat in legacy])


def key(token):
    return hashlib.sha256(token.encode()).digest()


def current(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        with request.app.state.store.connect() as db:
            row = db.execute("SELECT name FROM sessions JOIN operators USING(name) WHERE id=? AND expires>? AND enabled=1", (key(token),time())).fetchone()
            if row:
                return row["name"]
    raise HTTPException(401, "请登录后继续。")


def owned(request: Request, conversation_id: UUID):
    name = current(request)
    with request.app.state.store.connect() as db:
        if not db.execute("SELECT 1 FROM conversations WHERE id=? AND owner=?", (conversation_id.hex,name)).fetchone():
            raise HTTPException(404, "会话不存在")


@router.get("/session")
def session(request: Request):
    with request.app.state.store.connect() as db:
        setup = db.execute("SELECT 1 FROM operators LIMIT 1").fetchone() is None
    try:
        user = current(request)
    except HTTPException:
        user = None
    return {"setup": setup, "username": user}


@router.post("/setup")
def setup(data: Setup, request: Request, response: Response):
    try:
        create_user(request.app.state.store, data.username.strip(), data.password.get_secret_value(), first=True, legacy=data.legacy)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return login(data, request, response)


@router.post("/login")
def login(data: Credentials, request: Request, response: Response):
    name, password = data.username.strip(), data.password.get_secret_value()
    now = time()
    with request.app.state.store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM login_attempts WHERE stamp<?", (now-60,))
        if db.execute("SELECT count(*) FROM login_attempts").fetchone()[0] >= 10:
            raise HTTPException(429, "尝试次数过多，请一分钟后再试。")
        attempt = db.execute("INSERT INTO login_attempts(stamp) VALUES (?)", (now,)).lastrowid
        row = db.execute("SELECT salt,digest FROM operators WHERE name=? AND enabled=1", (name,)).fetchone()
    digest = derive(password[:129], row["salt"] if row else bytes(16))
    if not row or not secrets.compare_digest(digest, row["digest"]):
        raise HTTPException(401, "账号或密码不正确。")
    token = secrets.token_urlsafe(32)
    with request.app.state.store.connect() as db:
        db.execute("DELETE FROM login_attempts WHERE id=?", (attempt,))
        db.execute("DELETE FROM sessions WHERE expires<=? OR id=?", (now,key(request.cookies.get(COOKIE,""))))
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (key(token),name,now+LIFETIME))
    ops=request.app.state.ops
    with ops.engine.begin() as db:
        ops.log(db,name,"登录")
    response.set_cookie(COOKIE, token, max_age=LIFETIME, httponly=True, samesite="strict",
                        secure=request.url.scheme=="https", path="/api")
    return {"username":name,"setup":False}


@router.post("/logout")
def logout(request: Request, response: Response):
    with request.app.state.store.connect() as db:
        db.execute("DELETE FROM sessions WHERE id=?", (key(request.cookies.get(COOKIE,"")),))
    response.delete_cookie(COOKIE,path="/api")
    return {"username":None,"setup":False}


if __name__ == "__main__":
    from .settings import Settings
    from .store import Store
    name = input("新账号：").strip()
    password = getpass("密码：")
    if password != getpass("再次输入密码："):
        raise SystemExit("两次密码不同。")
    create_user(Store(Settings.from_env().state_dir),name,password)
    print("已创建值班账号。")
