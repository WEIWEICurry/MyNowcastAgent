import asyncio
from contextlib import asynccontextmanager
import logging
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field, field_validator

from .agent import Agent
from .llm import Analyst
from .remote import SshTransport
from .settings import Settings
from .store import BusyConversation, ConflictingMessage, MissingConversation, Store


log = logging.getLogger(__name__)


class Message(BaseModel):
    client_message_id: UUID
    text: str = Field(min_length=1, max_length=2000)

    @field_validator("text", mode="before")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value


def create_app(settings=None, transport=None, analyst=None):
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
                except Exception:
                    log.exception("Task worker loop failed")
                try:
                    await asyncio.wait_for(stopping.wait(), timeout=0.5)
                except TimeoutError:
                    pass

        with SqliteSaver.from_conn_string(str(settings.state_dir / "graph.sqlite3")) as saver:
            engine = Agent(store, settings, analyst or Analyst(settings), transport or SshTransport(settings), saver)
            app.state.agent = engine
            process = asyncio.create_task(work(engine))
            try:
                yield
            finally:
                stopping.set()
                await process

    app = FastAPI(title="雷达回波短临风险研判 Agent", lifespan=lifespan)

    @app.get("/api/health")
    def health():
        return {"status": "ready", "llm_configured": settings.llm_configured}

    @app.post("/api/conversations", status_code=201)
    def create_conversation():
        return {"conversation_id": app.state.store.create()}

    @app.post("/api/conversations/{conversation_id}/messages", status_code=202)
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

    @app.get("/api/conversations/{conversation_id}/events")
    def events(conversation_id: UUID, after: int = Query(0, ge=0)):
        try:
            return {"events": app.state.agent.events(conversation_id.hex, after)}
        except MissingConversation as error:
            raise HTTPException(404, "会话不存在") from error

    return app


app = create_app()
