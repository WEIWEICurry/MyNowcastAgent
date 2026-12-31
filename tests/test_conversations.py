from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from tests import login_operator

from backend.main import create_app
from backend.settings import Settings
from backend.store import BusyConversation, Store


class ConversationTests(unittest.TestCase):
    def test_busy(self):
        with TemporaryDirectory() as tmp:
            store = Store(tmp)
            chat = store.create()
            store.enqueue(chat, uuid4().hex, "test")
            with self.assertRaises(BusyConversation):
                store.delete(chat)
            self.assertEqual(len(store.events(chat, 0)), 1)

    def test_rename_delete(self):
        with TemporaryDirectory() as tmp:
            config = Settings(Path(tmp), None, None, "", None, "")
            app = create_app(config)
            with TestClient(app) as client:
                login_operator(client)
                def create():
                    return "/api/conversations/" + client.post("/api/conversations").json()["conversation_id"]
                chat, other = create(), create()
                for title in (" ", "a"*81):
                    self.assertEqual(client.patch(chat, json={"title":title}).status_code, 422)
                client.patch(chat, json={"title":"  交班记录  "})
                turn = uuid4().hex
                client.post(chat+"/messages", json={"client_message_id":turn,"text":"有哪些可用个例？"})
                for _ in range(60):
                    packet = client.get(chat+"/events").json()
                    if packet["events"][-1]["kind"] == "assistant":
                        break
                    time.sleep(.1)
                self.assertEqual(packet["title"], "交班记录")
                def count():
                    db = sqlite3.connect(Path(tmp)/"graph.sqlite3")
                    try:
                        return db.execute("SELECT count(*) FROM checkpoints WHERE thread_id=?", (turn,)).fetchone()[0]
                    finally:
                        db.close()
                self.assertGreater(count(), 0)
                self.assertEqual(client.delete(chat).status_code, 200)
                self.assertEqual(count(), 0)
                self.assertEqual(client.get(chat+"/events").status_code, 404)
                self.assertEqual(client.get(other+"/events").status_code, 200)
