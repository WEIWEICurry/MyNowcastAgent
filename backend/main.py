import asyncio
from contextlib import asynccontextmanager
import logging
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Depends, Request, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field, field_validator

from .agent import Agent
from . import access, business
from .operations import Operations
from .llm import Analyst
from .remote import SshTransport
from .settings import Settings
from .store import BusyConversation, ConflictingMessage, MissingConversation, Store
from .weather import QWeather, WeatherService


log = logging.getLogger(__name__)


class Message(BaseModel):
    client_message_id: UUID
    text: str = Field(min_length=1, max_length=2000)

    @field_validator("text", mode="before")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value


class RenameConversation(BaseModel):
    title: str = Field(min_length=1, max_length=80)

    @field_validator("title", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


class CreateConversation(BaseModel):
    mode: Literal["live", "replay", "beijing"] = "replay"


def create_app(settings=None, transport=None, analyst=None, weather=None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        store = Store(settings.state_dir)
        app.state.store = store
        stopping = asyncio.Event()

        async def work(engine):
            while not stopping.is_set():
                try:
                    await asyncio.to_thread(engine.cycle)
                    await asyncio.to_thread(engine.ops.flush)
                except Exception:
                    log.exception("Task worker loop failed")
                try:
                    await asyncio.wait_for(stopping.wait(), timeout=0.5)
                except TimeoutError:
                    pass

        with (
            httpx.Client(base_url=settings.weather_url or "", headers={"X-QW-Api-Key": settings.qweather_key},
                         timeout=8) as weather_client,
            SqliteSaver.from_conn_string(str(settings.state_dir / "graph.sqlite3")) as saver,
        ):
            provider = QWeather(weather_client) if settings.weather_url and settings.qweather_key else None
            weather_service = weather or WeatherService(provider)
            app.state.weather = weather_service
            engine = Agent(store, settings, analyst or Analyst(settings), transport or SshTransport(settings), saver, weather_service)
            engine.ops = app.state.ops = Operations(store,settings,engine.transport)
            app.state.agent = engine
            process = asyncio.create_task(work(engine))
            try:
                yield
            finally:
                stopping.set()
                await process
                engine.ops.engine.dispose()

    app = FastAPI(title="雷达回波短临风险研判 Agent", lifespan=lifespan)

    app.include_router(access.router)
    app.include_router(business.router)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET","HEAD","OPTIONS") and request.headers.get("x-nowcast") != "workbench":
            return JSONResponse({"detail":"请求来源无效。"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/conversations")
    def conversations(owner: str = Depends(access.current)):
        return app.state.store.history(owner)

    @app.get("/api/health")
    def health():
        return {"status": "ready", "llm_configured": settings.llm_configured,
                "weather_configured": app.state.weather.configured}

    @app.post("/api/conversations", status_code=201)
    def create_conversation(conversation: CreateConversation | None = None, owner: str = Depends(access.current)):
        mode = conversation.mode if conversation else "replay"
        return {"conversation_id": app.state.store.create(mode,owner)}

    @app.patch("/api/conversations/{conversation_id}", dependencies=[Depends(access.owned)])
    def rename(conversation_id: UUID, data: RenameConversation):
        try:
            app.state.store.rename(conversation_id.hex, data.title)
        except MissingConversation as error:
            raise HTTPException(404, "会话不存在") from error
        return {"title": data.title}

    @app.delete("/api/conversations/{conversation_id}", dependencies=[Depends(access.owned)])
    def delete(conversation_id: UUID):
        try:
            app.state.store.delete(conversation_id.hex)
        except MissingConversation as error:
            raise HTTPException(404, "会话不存在") from error
        except BusyConversation as error:
            raise HTTPException(409, "该对话仍有任务执行中，请完成后再删除。") from error
        return {"deleted": True}

    @app.post("/api/conversations/{conversation_id}/messages", status_code=202, dependencies=[Depends(access.owned)])
    def message(conversation_id: UUID, message: Message):
        try:
            app.state.store.enqueue(conversation_id.hex, message.client_message_id.hex, message.text)
        except MissingConversation as error:
            raise HTTPException(404, "会话不存在") from error
        except BusyConversation as error:
            raise HTTPException(409, "本轮研判正在执行，请等待结果或查看任务状态。") from error
        except ConflictingMessage as error:
            raise HTTPException(409, "该消息编号已用于另一条消息。") from error
        return {"turn_id": message.client_message_id.hex}

    @app.get("/api/conversations/{conversation_id}/events", dependencies=[Depends(access.owned)])
    def events(conversation_id: UUID, after: int = Query(0, ge=0)):
        try:
            packet = {"events": app.state.agent.events(conversation_id.hex, after)}
            if after == 0:
                packet["title"] = app.state.store.title(conversation_id.hex)
            return packet
        except MissingConversation as error:
            raise HTTPException(404, "会话不存在") from error

    return app


app = create_app()
