from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase

from fastapi.testclient import TestClient

from backend.access import COOKIE, create_user
from backend.main import create_app
from backend.settings import Settings
from backend.store import Store


class AccessTests(TestCase):
    def test_accounts(self):
        with TemporaryDirectory() as tmp:
            store = Store(tmp)
            legacy = store.create()
            unrelated = store.create()
            app = create_app(Settings(Path(tmp),None,None,"",None,""))
            with TestClient(app) as client:
                creds = {"legacy":[legacy],"username":"北京值班","password":"test-only-pass"}
                self.assertEqual(client.post("/api/auth/setup",json=creds).status_code,403)
                client.headers["X-Nowcast"] = "workbench"
                self.assertEqual(client.post("/api/conversations").status_code,401)
                self.assertTrue(client.get("/api/auth/session").json()["setup"])
                client.post("/api/auth/setup",json=creds).raise_for_status()
                self.assertEqual(client.post("/api/auth/setup",json=creds).status_code,409)
                self.assertEqual([r["id"] for r in client.get("/api/conversations").json()],[legacy])
                self.assertEqual(client.get(f"/api/conversations/{unrelated}/events").status_code,404)
                chat = client.post("/api/conversations").json()["conversation_id"]
                cookie = client.cookies[COOKIE]
                client.post("/api/auth/logout").raise_for_status()
                client.cookies.set(COOKIE,cookie,path="/api")
                self.assertEqual(client.get("/api/conversations").status_code,401)
                client.cookies.clear()
                create_user(store,"other","other-test-password")
                creds["username"]="other"
                self.assertEqual(client.post("/api/auth/login",json=creds).status_code,401)
                creds["password"]="other-test-password"
                client.post("/api/auth/login",json=creds).raise_for_status()
                self.assertEqual(client.get("/api/conversations").json(),[])
                path = "/api/conversations/"+chat
                self.assertEqual(client.get(path+"/events").status_code,404)
                self.assertEqual(client.patch(path,json={"title":"test"}).status_code,404)
                self.assertEqual(client.post(path+"/messages",json={}).status_code,404)
                self.assertEqual(client.delete(path).status_code,404)
                with store.connect() as db:
                    db.execute("UPDATE sessions SET expires=0")
                self.assertEqual(client.get("/api/conversations").status_code,401)
