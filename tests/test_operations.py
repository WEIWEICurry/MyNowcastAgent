import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

import numpy as np
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.settings import Settings
from tests import login_operator
from worker.evidence import build_evidence
from worker.registry import MODELS


class ReplayRemote:
    def __init__(self):
        self.results = {}

    def submit(self, job, model, case, cutoff, threshold):
        n = 101 if "cikm" in model else 256
        data = np.full((11,n,n),55.)
        info = build_evidence(data[1:],data[0],data[0]>0,cutoff,threshold,True)
        self.results[job] = dict(model=model, case_id=case, cutoff=cutoff, version=MODELS[model]["version"],
                                 horizon=10, unit="dBZ", elapsed_seconds=1., artifact="forecast.npz", **info)
        return self.status(job)

    def status(self, job):
        return dict(job_id=job,status="succeeded",result=self.results[job])

    def request(self, query):
        if query["operation"]=="inventory":
            return dict(days=[dict(date="2025-07-05",count=2,missing=1)])
        return dict(error="missing",available=["CRF"])


class BusinessTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.remote=ReplayRemote()
        app=create_app(Settings(Path(temp.name),None,None,"",None,""),self.remote)
        self.client=self.enterContext(TestClient(app))
        self.assertEqual(self.client.get("/api/ops/board").status_code,401)
        login_operator(self.client)

    def post(self, path, **body):
        return self.client.post("/api/ops/"+path,json=body)

    def board(self):
        return self.client.get("/api/ops/board").json()

    def wait_board(self):
        for _ in range(100):
            state=self.board()
            if state["jobs"] and all(j["status"]=="完成" for j in state["jobs"]):
                return state
            time.sleep(.1)
        self.fail("forecast never completed")

    def test_rules_dual_and_review(self):
        self.assertTrue(self.board()["admin"])
        self.assertEqual(len(self.board()["objects"]),29)
        self.post("rule",name="海淀区",enabled=False,radius=2,duration=2,fraction=.01).raise_for_status()
        self.assertEqual(self.post("launch",model="both",cutoff=22).status_code,422)
        ids=self.post("launch",model="both",cutoff=10).json()["ids"]
        self.assertEqual(self.post("launch",model="both",cutoff=10).json()["ids"],ids)
        b=self.wait_board()
        self.assertEqual(len(self.remote.results),2)
        self.assertEqual(len(b["risks"]),56)
        self.assertNotIn("海淀区",{r["place"] for r in b["risks"]})
        result=self.client.get("/api/ops/result/"+ids[0]).json()
        self.assertEqual(result["times"][-1],"04:33")
        self.assertEqual(len(result["images"]),11)
        url="risk/"+b["risks"][0]["id"]
        self.assertEqual(self.post(url,state=3,note="").status_code,409)
        self.post(url,state=1,note="").raise_for_status()
        self.assertEqual(self.post(url,state=2,note=" ").status_code,422)
        self.post(url,state=2,note="核对完成").raise_for_status()
        self.post(url,state=3,note="").raise_for_status()
        self.assertEqual(len(self.client.get("/api/ops/"+url).json()),4)
        self.assertEqual(self.post("launch",model="both",cutoff=10).json()["ids"],ids)

    def test_isolation_and_roles(self):
        self.post("launch",model="MS_DIMNet",cutoff=10).raise_for_status()
        b=self.wait_board()
        other=dict(username="duty2",password="temporary-12345")
        self.post("users",name=other["username"],action="create",password=other["password"]).raise_for_status()
        self.client.post("/api/auth/login",json=other).raise_for_status()
        self.assertFalse(self.board()["admin"])
        self.assertEqual(self.board()["jobs"],[])
        self.assertEqual(self.board()["risks"],[])
        self.assertEqual(self.client.get("/api/ops/result/"+b["jobs"][0]["job"]).status_code,404)
        self.assertEqual(self.post("risk/"+b["risks"][0]["id"],state=1,note="").status_code,409)
        for path in ("audit","users"):
            self.assertEqual(self.client.get("/api/ops/"+path).status_code,403)
        self.assertEqual(self.post("users",name="operator",action="disable").status_code,403)
        self.assertEqual(self.post("scan").status_code,403)
        self.assertEqual(self.client.get("/api/ops/preview?date=2025-07-05&minute=213&product=KDP").status_code,422)

    def test_agent_reads_business_state(self):
        self.post("scan").raise_for_status()
        self.post("launch",model="MS_DIMNet",cutoff=10).raise_for_status()
        self.wait_board()
        chat=self.client.post("/api/conversations",json=dict(mode="beijing")).json()["conversation_id"]
        for query,word in [("雷达数据完整吗","缺 1"),("有多少条风险事件","29 条"),("用 MS_DIMNet 从 03:33 开始值班","仅为回波")]:
            turn=uuid4().hex
            base="/api/conversations/"+chat
            self.client.post(base+"/messages",json=dict(client_message_id=turn,text=query)).raise_for_status()
            for _ in range(100):
                rows=self.client.get(base+"/events").json()["events"]
                if rows[-1]["kind"]=="assistant":
                    break
                time.sleep(.1)
            self.assertIn(word,rows[-1]["text"])
        self.assertEqual(len(self.remote.results),1)
        self.assertEqual(len(self.board()["risks"]),29)
