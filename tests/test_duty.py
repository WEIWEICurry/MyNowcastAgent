import base64
import json
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
import numpy as np

from backend.agent import Agent, display_names
from backend.assessment import ForecastResult
from backend.duty import compare, rank, request, respond, spans
from backend.llm import Analyst, local_intent
from backend.settings import Settings
from backend.store import Store
from worker.evidence import build_evidence
from worker.registry import CASES, MODELS


def result(model, case, cutoff):
    """Counts in a 34x34 tile. Outside CIKM and NJU archives."""
    field = np.zeros((11, 102, 102))
    if cutoff == 5:
        field[1:, 68:, 68:] = 1
        field[1:, 68:85, 34:68] = 1
        field[1:, :7, :34] = 1
        field[5, 34, 34:39] = 1
    elif cutoff == 6:
        field[:, 68:78, 68:] = 1
        field[1, 68:78, 34:68] = 1
        field[1:, :3, :34] = 1
        field[2:, 34:40, 34:68] = 1
    meta = MODELS[model]
    threshold = 40 if meta["unit"] == "dBZ" else .4
    return {
        "case_id": case, "model": model, "cutoff": cutoff, "unit": meta["unit"],
        "version": meta["version"], "artifact": "forecast.npz", "horizon": 10,
        "elapsed_seconds": 1, **build_evidence(field[1:], field[0], np.ones_like(field[0], bool), cutoff, threshold),
    }


class DutyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Settings(Path(tmp.name), None, None, "", None, "")
        self.store = Store(tmp.name)
        self.conversation = self.store.create()
        saver = SqliteSaver.from_conn_string(":memory:")
        self.addCleanup(saver.__exit__, None, None, None)
        self.transport = Mock()
        self.transport.submit.side_effect = lambda job, model, case, cutoff, threshold: {
            "job_id": job, "status": "succeeded", "result": result(model, case, cutoff)}
        self.agent = Agent(self.store, self.settings, Analyst(self.settings), self.transport, saver.__enter__(), None)

    def ask(self, text, turn=None):
        self.store.enqueue(self.conversation, turn or uuid4().hex, text)
        for _ in range(2):
            self.agent.cycle()
        return self.store.events(self.conversation, 0)[-1]

    def test_shift(self):
        self.assertIn("请选择", self.ask("未来半小时优先复核两个区域")["text"])
        first = self.ask("就用 CIKM-001")["duty"]
        self.assertEqual(first["selected"], ["C3", "C2"])
        self.assertEqual(len(first["images"]), 6)
        turn = uuid4().hex
        prompt = "推进一帧，刚才第二个怎么样了"
        second = self.ask(prompt, turn)
        self.assertEqual(second["duty"]["focus"], "C2")
        self.assertIn("仅在 +6", second["text"])
        self.assertEqual(second["duty"]["selected"], ["C3", "A1"])
        self.assertEqual(self.ask(prompt, turn)["id"], second["id"])
        check = self.ask("B2 第10帧实况证实了吗")
        self.assertIn("尚未到达", check["text"])
        self.assertIn("0.43% → 17.65%", check["text"])
        self.assertNotIn("10", self.store.context(self.conversation)["zone_obs"])
        self.assertIn("100.00%，实况 29.41%", self.ask("上轮 C3 准吗")["text"])
        self.assertEqual(self.ask("前18分钟")["duty"]["minutes"], 18)
        self.assertEqual(self.ask("再给一个")["duty"]["selected"], ["C3","A1","B2"])
        self.ask("A1 标记待核实，备注：推进一帧前核对视频")
        draft = self.ask("生成交班稿")["duty"]["draft"]
        self.assertIn("A1 第 6 帧 待核实", draft)
        self.assertEqual(self.ask("确认交班")["handover"], draft)
        self.assertNotIn("handover", self.ask("确认交班"))
        self.assertEqual(self.transport.submit.call_count, 2)

    def test_empty_incompatible_and_failure(self):
        with patch.dict(CASES["NJU-216-000"], channels=["dBZ","ZDR"]):
            self.assertIn("KDP", self.ask("NJU-216-000 开始值班")["text"])
            self.transport.submit.assert_not_called()
        card = self.ask("NJU-216-000 开始值班")["duty"]
        self.assertEqual(card["unit"], "dBZ")
        self.assertEqual(card["selected"], [])
        self.assertEqual(self.ask("前5分钟")["duty"]["images"], card["images"][:1])
        self.transport.submit.side_effect = lambda job,*args: {"job_id":job,"status":"failed","error":"inference_timeout"}
        self.assertTrue(self.ask("推进一帧")["failed"])
        self.assertEqual(self.store.context(self.conversation)["cutoff"], 10)
        with patch.dict(CASES["NJU-216-000"], frames=10):
            self.assertIn("回放结束", self.ask("推进一帧")["text"])
        self.assertEqual(self.transport.submit.call_count, 2)

    def test_common_mask_and_missing(self):
        field = np.zeros((11,101,101))
        field[1, :4, :] = 1
        def data(mask, threshold):
            return {"horizon":10, **build_evidence(field[1:], field[0], mask, 5, threshold)}
        valid = np.ones((101,101), bool)
        a = data(valid, .5)
        valid[:4] = False
        b = data(valid, .5)
        self.assertEqual(compare(a,b,"A1",0), {"old":0,"new":0,"valid":30*34})
        valid[:10] = False
        self.assertIsNone(compare(a,data(valid,.5),"A1",0))
        for record in (data(valid,.5), data(valid,None)):
            rows = rank(record, {"minutes":30,"k":2},self.settings)
            self.assertEqual(rows[0]["status"], "待核查")
        self.assertEqual(spans([.01,.02,None,.01,.01,.01],.01,2), [[1,2],[4,6]])

    def test_bad_references(self):
        self.ask("CIKM-001 开始值班")
        ctx = self.store.context(self.conversation)
        llm = Mock()
        llm.select.return_value = SimpleNamespace(evidence_ids=["unknown"])
        out = respond(ctx,request("复核清单",ctx),self.settings,llm,"复核清单")
        self.assertFalse(out["llm"])
        self.assertEqual(llm.select.call_count,2)
        json.dumps(out, allow_nan=False)

    def test_sarpolnet_compatibility(self):
        key = "forecast_njucpol_dualpol"
        for label in ("SARPolNet", "sar pol net", "Work2"):
            self.assertEqual(local_intent("用"+label+"起报").model, key)
        old = result(key,"NJU-216-000",10)
        old["version"] = "Work2 B_best epoch25"
        self.assertEqual(ForecastResult.model_validate(old).version, "SARPolNet B_best epoch25")
        event = {"kind":"assistant", "text":"使用Work2预报", "duty":{"version":old["version"],
                 "draft":"Work2 人工记录：Work2 备注"}}
        display_names(event)
        self.assertEqual(event["text"], "使用SARPolNet预报")
        self.assertEqual(event["duty"]["draft"], "SARPolNet 人工记录：Work2 备注")
        self.assertNotIn("CIKM",self.ask("用 SARPolNet 开始值班")["text"])
        self.assertNotIn("duty",self.ask("用 CIKM-001") )
        self.transport.submit.assert_not_called()

    def test_analytical_followups(self):
        self.ask("CIKM-001 值班，前 30 分钟看 2 个区域")
        self.ask("推进一帧")
        compare = self.ask("比较 A1 和 B2 应该先看哪里？")
        self.assertIn("A1 → B2",compare["text"])
        self.assertIn("更早",compare["text"])
        peak = self.ask("B2 最大覆盖率是什么时候？")["duty"]
        self.assertEqual((peak["lead"],peak["focus"]),(2,"B2"))
        strongest = self.ask("它的回波最强在什么时候？")["duty"]
        self.assertEqual(strongest["analysis"], "intensity")
        self.assertEqual(strongest["focus"],"B2")
        self.assertEqual(self.ask("上轮误差最大的是哪里")["duty"]["lead"],0)
        updated = self.ask("预报修订最大的是哪里")["duty"]
        self.assertGreater(updated["lead"],0)
        self.assertEqual(len(updated["priorImages"]),6)
        hour = self.ask("复核清单改为前60分钟")["duty"]
        self.assertEqual(len(hour["priorImages"]),10)
        self.assertEqual(len(hour["images"]),11)
        self.assertEqual(self.transport.submit.call_count,2)

    def test_native_radar_preview(self):
        for side,scale in ((101,1),(256,80)):
            fields = np.zeros((2,side,side))
            mask = np.ones_like(fields[0],bool)
            mask[0,0] = False
            fields[1, -1,-1] = scale
            data = build_evidence(fields[1:],fields[0],mask,10,scale/2)
            frame = data["grid"][1]
            codec,size,encoded = frame["preview"].split(":")
            self.assertEqual((codec,size),("z",str(side)))
            raw = zlib.decompress(base64.b64decode(encoded))
            self.assertEqual((len(raw),raw[0],raw[-1]),(side*side,0,255))
            self.assertEqual(frame["zones"]["C3"]["peak"],scale)
