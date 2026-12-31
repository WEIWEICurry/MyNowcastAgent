from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from time import time
from uuid import uuid4


class BusyConversation(Exception):
    pass


class MissingConversation(Exception):
    pass


class ConflictingMessage(Exception):
    pass


def encode(payload):
    return json.dumps(payload, ensure_ascii=False, allow_nan=False)


class Store:
    def __init__(self, directory):
        Path(directory).mkdir(parents=True, exist_ok=True)
        self.path = Path(directory) / "application.sqlite3"
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS forecast_queue (
                    job TEXT PRIMARY KEY, owner TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS operators (
                    name TEXT PRIMARY KEY, salt BLOB NOT NULL, digest BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id BLOB PRIMARY KEY, name TEXT NOT NULL REFERENCES operators(name), expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, stamp REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, context TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS turns (
                    id TEXT PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations(id),
                    text TEXT NOT NULL, phase TEXT NOT NULL DEFAULT 'new', work TEXT,
                    created REAL NOT NULL, retry_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS conversation_turns ON turns(conversation, created);
                CREATE UNIQUE INDEX IF NOT EXISTS single_active_turn
                    ON turns(conversation) WHERE phase <> 'done';
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations(id),
                    turn TEXT NOT NULL REFERENCES turns(id), kind TEXT NOT NULL,
                    payload TEXT NOT NULL, created REAL NOT NULL
                );
            """)

            if "title" not in {r["name"] for r in db.execute("PRAGMA table_info(conversations)")}:
                db.execute("ALTER TABLE conversations ADD COLUMN title TEXT")

            if "owner" not in {r["name"] for r in db.execute("PRAGMA table_info(conversations)")}:
                db.execute("ALTER TABLE conversations ADD COLUMN owner TEXT REFERENCES operators(name)")

            columns = {r["name"] for r in db.execute("PRAGMA table_info(operators)")}
            if "admin" not in columns:
                db.execute("ALTER TABLE operators ADD COLUMN admin INTEGER NOT NULL DEFAULT 0")
                db.execute("UPDATE operators SET admin=1 WHERE rowid=(SELECT min(rowid) FROM operators)")
            if "enabled" not in columns:
                db.execute("ALTER TABLE operators ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")

    def owner(self, chat):
        with self.connect() as db:
            row = db.execute("SELECT owner FROM conversations WHERE id=?", (chat,)).fetchone()
            return row[0] if row else None

    def history(self, owner):
        with self.connect() as db:
            return [dict(row) for row in db.execute("""
                SELECT id, json_extract(context,'$.mode') AS mode, title IS NOT NULL AS renamed,
                       coalesce(title, (SELECT substr(text,1,80) FROM turns WHERE conversation=c.id
                                         ORDER BY created LIMIT 1), '未命名对话') AS title
                FROM conversations c WHERE owner=? ORDER BY rowid DESC
            """, (owner,))]

    def rename(self, conversation, title):
        with self.connect() as db:
            if not db.execute("UPDATE conversations SET title=? WHERE id=?", (title, conversation)).rowcount:
                raise MissingConversation()

    def delete(self, conversation):
        with self.connect() as db:
            db.execute("ATTACH DATABASE ? AS graph", (str(self.path.with_name("graph.sqlite3")),))
            db.execute("BEGIN IMMEDIATE")
            key = (conversation,)
            if not db.execute("SELECT 1 FROM conversations WHERE id=?", key).fetchone():
                raise MissingConversation()
            if db.execute("SELECT 1 FROM turns WHERE conversation=? AND phase <> 'done'", key).fetchone():
                raise BusyConversation()
            # SqliteSaver creates its tables lazily. Each turn has its own graph thread.
            tables = {r["name"] for r in db.execute("SELECT name FROM graph.sqlite_master WHERE type='table'")}
            for table in ("writes", "checkpoints"):
                if table in tables:
                    db.execute(f"DELETE FROM graph.{table} WHERE thread_id IN "
                               "(SELECT id FROM turns WHERE conversation=?)", key)
            db.execute("DELETE FROM events WHERE conversation=?", key)
            db.execute("DELETE FROM turns WHERE conversation=?", key)
            db.execute("DELETE FROM conversations WHERE id=?", key)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, mode="replay", owner=None):
        conversation = uuid4().hex
        with self.connect() as db:
            db.execute("INSERT INTO conversations (id, context, owner) VALUES (?, ?, ?)", (conversation, encode({"mode": mode}), owner))
        return conversation

    def enqueue(self, conversation, turn, text):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation,)).fetchone():
                raise MissingConversation()
            existing = db.execute("SELECT conversation, text FROM turns WHERE id = ?", (turn,)).fetchone()
            if existing:
                if existing["conversation"] != conversation or existing["text"] != text:
                    raise ConflictingMessage()
                return
            if db.execute("SELECT 1 FROM turns WHERE conversation = ? AND phase <> 'done'", (conversation,)).fetchone():
                raise BusyConversation()
            db.execute(
                "INSERT INTO turns (id, conversation, text, created) VALUES (?, ?, ?, ?)",
                (turn, conversation, text, time()),
            )
            self._event(db, conversation, turn, "user", {"text": text})

    def context(self, conversation):
        with self.connect() as db:
            row = db.execute("SELECT context FROM conversations WHERE id = ?", (conversation,)).fetchone()
            if row is None:
                raise MissingConversation()
            return json.loads(row[0])

    def title(self, conversation):
        with self.connect() as db:
            row = db.execute("SELECT title FROM conversations WHERE id=?", (conversation,)).fetchone()
            return row["title"] if row else None

    def events(self, conversation, after):
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation,)).fetchone():
                raise MissingConversation()
            return [
                {"id": row["id"], "turn_id": row["turn"], "kind": row["kind"],
                 "created": row["created"], **json.loads(row["payload"])}
                for row in db.execute(
                    "SELECT * FROM events WHERE conversation = ? AND id > ? ORDER BY id LIMIT 100",
                    (conversation, after),
                )
            ]

    def ready(self):
        with self.connect() as db:
            return [
                {**dict(row), "work": json.loads(row["work"]) if row["work"] else {}}
                for row in db.execute(
                    "SELECT * FROM turns WHERE phase <> 'done' AND retry_at <= ? ORDER BY retry_at, created LIMIT 12",
                    (time(),),
                )
            ]

    @staticmethod
    def _event(db, conversation, turn, kind, payload):
        db.execute(
            "INSERT INTO events (conversation, turn, kind, payload, created) VALUES (?, ?, ?, ?, ?)",
            (conversation, turn, kind, encode(payload), time()),
        )

    def progress(self, turn, phase, work, state, text=None, delay=0):
        with self.connect() as db:
            db.execute(
                "UPDATE turns SET phase = ?, work = ?, retry_at = ? WHERE id = ?",
                (phase, encode({**work, "progress": state}), time() + delay, turn["id"]),
            )
            if text and turn["work"].get("progress") != state:
                self._event(db, turn["conversation"], turn["id"], "progress", {
                    "text": text, "status": state, "job_id": turn["id"],
                    **{key: work[key] for key in ("case_id", "cutoff", "model") if key in work},
                })

    def finish(self, turn, message, context=None, **metadata):
        with self.connect() as db:
            if context is not None:
                db.execute(
                    "UPDATE conversations SET context = ? WHERE id = ?",
                    (encode(context), turn["conversation"]),
                )
            if context and context.get("mode")=="beijing" and metadata.get("job_id") and not turn["work"].get("source"):
                owner = db.execute("SELECT owner FROM conversations WHERE id=?", (turn["conversation"],)).fetchone()
                if owner and owner[0]:
                    payload = dict(result=context["result"], findings=metadata.get("duty",{}).get("findings",[]),
                                   chat=turn["conversation"], created=turn["created"])
                    db.execute("INSERT OR IGNORE INTO forecast_queue VALUES (?,?,?)",
                               (turn["id"],owner[0],encode(payload)))
            db.execute("UPDATE turns SET phase = 'done' WHERE id = ?", (turn["id"],))
            self._event(db, turn["conversation"], turn["id"], "assistant", {"text": message, **metadata})
