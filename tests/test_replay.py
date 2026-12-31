import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
from tests import login_operator
import httpx
from openai import OpenAI

from backend.assessment import ForecastResult, assess, question_scope, reply_from_facts
from backend.llm import Analyst, local_intent
from backend.main import create_app
from backend.remote import RemoteUnavailable
from backend.settings import Settings
from worker.registry import CASES, MODELS, REPORT_MODELS, compatible


def settings(path, key="", model="", base=None):
    return Settings(Path(path), "radar-user@example.invalid", "/srv/worker.py", key, base, model)


def make_result(model_id, case_id, cutoff, coverage=0.02):
    model = REPORT_MODELS[model_id]
    evidence = {"valid_pixels": 10000, "peak": 46.0, "coverage": coverage, "region": "网格右上"}
    return {
        "model": model_id, "case_id": case_id, "cutoff": cutoff, "horizon": model["horizon"],
        "unit": model["unit"], "version": model["version"], "elapsed_seconds": 1.25,
        "artifact": "forecast.npz", "threshold": 40 if model["unit"] == "dBZ" else 0.15,
        "observation": evidence,
        "frames": [
            {"lead": lead, "target_frame": cutoff + lead, **evidence}
            for lead in range(1, model["horizon"] + 1)
        ],
    }


class TestTransport:
    def __init__(self):
        self.submissions = {}
        self.fail_once = False
        self.broken = False

    def submit(self, job_id, model, case_id, cutoff, threshold):
        self.submissions[job_id] = (model, case_id, cutoff)
        if self.fail_once:
            self.fail_once = False
            raise RemoteUnavailable()
        return {"job_id": job_id, "status": "running"}

    def status(self, job_id):
        if self.broken:
            return {"job_id": job_id, "status": "failed", "error": "inference_timeout"}
        return {
            "job_id": job_id, "status": "succeeded",
            "result": make_result(*self.submissions[job_id]),
        }


class ReplayTests(unittest.TestCase):
    def test_model_compatibility(self):
        self.assertTrue(compatible(CASES["CIKM-001"], MODELS["forecast_cikm_dbz"]))
        self.assertFalse(compatible(CASES["NJU-216-000"], MODELS["forecast_cikm_dbz"]))
        broken = {**CASES["NJU-216-000"], "channels": ["dBZ", "ZDR"]}
        self.assertFalse(compatible(broken, MODELS["forecast_njucpol_dualpol"]))
        self.assertEqual(local_intent("用三变量外推 216 号事件").case_id, "NJU-216-000")
        self.assertIsNone(local_intent("回放 CIKM-001 或 CIKM-002").case_id)

    def test_natural_forecast_questions(self):
        for text, topic, minutes in (
            ("未来一小时可能有降雨吗？", "rain", 60),
            ("接下来半个小时会不会下雨", "rain", 30),
            ("未来四十五分钟强回波会增强吗", "echo", 45),
            ("一个半小时内还会有雨吗", "rain", 90),
            ("这场雨还能持续多久", "rain", None),
            ("接下来天气怎么样", "rain", None),
        ):
            with self.subTest(text=text):
                intent = local_intent(text)
                self.assertEqual((intent.action, intent.topic, intent.minutes), ("forecast", topic, minutes))
                self.assertFalse(intent.live)
        self.assertTrue(local_intent("南京未来一小时会不会下雨").live)
        self.assertTrue(local_intent("我这里未来一小时有雨吗").live)
        self.assertEqual(local_intent("就用 216 号").case_id, "NJU-216-000")
        self.assertEqual(local_intent("用单变量那个").action, "begin")
        self.assertEqual(local_intent("CIKM-0010未来会下雨吗").case_id, "CIKM-0010")
        self.assertEqual(local_intent("两种模型适用场景有什么区别").action, "help")

    def test_dataset_intervals_and_forecast_horizon(self):
        for model, case, cutoff, interval, frames in (
            ("forecast_cikm_dbz", "CIKM-001", 5, 6, 10),
            ("forecast_njucpol_dualpol", "NJU-216-000", 10, 6, 10),
        ):
            with self.subTest(case=case):
                result = ForecastResult.model_validate(make_result(model, case, cutoff))
                self.assertEqual(result.frame_interval_minutes, interval)
                self.assertEqual(result.lead_minutes(1), interval)
                self.assertEqual(result.lead_minutes(frames), 60)
                self.assertIn("覆盖你问的一小时", question_scope({"minutes": 60}, result))
                self.assertIn("60 分钟以后的时段超出", question_scope({"minutes": 90}, result))
                self.assertIn("早于首个预报时效", question_scope({"minutes": 4}, result))

    def test_risk_lifecycle_and_aligned_change(self):
        config = settings(".")
        model = "forecast_njucpol_dualpol"
        case = "NJU-216-000"
        first = ForecastResult.model_validate(make_result(model, case, 10))
        second = ForecastResult.model_validate(make_result(model, case, 11, 0.03))
        clear = ForecastResult.model_validate(make_result(model, case, 12, 0))
        missing = ForecastResult.model_validate(make_result(model, case, 12, None))
        self.assertEqual(assess(first, None, False, config)["status"], "首次触发")
        active = assess(second, first, True, config)
        self.assertEqual(active["status"], "持续关注")
        self.assertIn("9 个目标帧", active["facts"]["change"])
        self.assertIn("+1.00", active["facts"]["change"])
        self.assertFalse(assess(clear, second, True, config)["active"])
        self.assertEqual(assess(missing, second, True, config)["status"], "证据不足")
        gaps = make_result(model, case, 10, 0)
        gaps["frames"][0]["coverage"] = gaps["frames"][2]["coverage"] = 0.02
        self.assertEqual(assess(ForecastResult.model_validate(gaps), None, False, config)["status"], "本次未达条件")
        payload = reply_from_facts(assess(missing, None, False, config), missing, "看 +1 帧", 1, Analyst(config))
        self.assertIsNone(payload["forecast"]["frames"][0]["coverage"])
        self.assertEqual(payload["forecast"]["status"], "证据不足")
        payload = reply_from_facts(assess(clear, None, False, config), clear, "看 +1 帧", 1, Analyst(config))
        self.assertEqual(payload["forecast"]["frames"][0]["coverage"], 0)

    def test_deepseek_transport_schema_and_evidence_validation(self):
        arguments = {"action": "begin", "case_id": "NJU-216-000", "model": "forecast_njucpol_dualpol"}

        def handler(request):
            payload = json.loads(request.content)
            self.assertEqual(request.url.path, "/chat/completions")
            self.assertEqual(payload["model"], "deepseek-v4-flash")
            self.assertEqual(payload["thinking"], {"type": "disabled"})
            tool = payload["tool_choice"]["function"]["name"]
            result = arguments if tool == "interpret_request" else {
                "evidence_ids": ["invented"], "review": "next_frame",
            }
            return httpx.Response(200, json={
                "id": "local-test", "model": payload["model"], "created": 0, "object": "chat.completion",
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "role": "assistant", "tool_calls": [{
                        "id": "local-tool", "type": "function",
                        "function": {"name": tool, "arguments": json.dumps(result)},
                    }],
                }}],
            })

        analyst = Analyst(settings(".", "test-only", "deepseek-v4-flash", "https://api.deepseek.com"))
        analyst.client.close()
        with OpenAI(
            api_key="test-only", base_url="https://api.deepseek.com",
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        ) as client:
            analyst.client = client
            self.assertEqual(analyst.interpret("按双偏振分析这场", {}).case_id, "NJU-216-000")
            self.assertIsNone(analyst.select({"risk": "材料"}, "为什么告警"))
            arguments.update(action="forecast", topic="rain", minutes=60, lead=12)
            intent = analyst.interpret("未来一小时可能有降雨吗", {"case_id": "NJU-216-000"})
            self.assertEqual(intent.minutes, 60)
            self.assertIsNone(intent.lead)

    def turn(self, client, conversation, message, ident=None):
        ident = ident or uuid4().hex
        response = client.post(f"/api/conversations/{conversation}/messages", json={
            "client_message_id": ident, "text": message,
        })
        self.assertEqual(response.status_code, 202, response.text)
        return ident

    def wait_reply(self, client, conversation, turn):
        until = monotonic() + 15
        while monotonic() < until:
            response = client.get(f"/api/conversations/{conversation}/events")
            for event in response.json()["events"]:
                if event["turn_id"] == turn and event["kind"] == "assistant":
                    return event
            sleep(0.08)
        self.fail(f"turn did not finish: {response.json()}")

    def test_graph_http_replay_and_duplicate(self):
        with TemporaryDirectory() as directory:
            remote = TestTransport()
            config = settings(directory)
            with TestClient(create_app(config, remote)) as client:
                login_operator(client)
                conversation = client.post("/api/conversations").json()["conversation_id"]
                wrong = self.turn(client, conversation, "用三变量回放 CIKM-001")
                self.assertIn("不满足", self.wait_reply(client, conversation, wrong)["text"])
                first = self.turn(client, conversation, "开始回放 CIKM-001")
                self.turn(client, conversation, "开始回放 CIKM-001", first)
                reply = self.wait_reply(client, conversation, first)
                self.assertEqual(reply["cutoff"], 5)
                self.assertEqual(reply["model"], "forecast_cikm_dbz")
                self.assertEqual(list(remote.submissions), [first])
                self.assertEqual(reply["risk_status"], "首次触发")
                report = reply["forecast"]
                self.assertEqual(len(report["frames"]), 10)
                self.assertEqual(report["frame_interval_minutes"], 6)
                self.assertEqual(report["model_input"], {
                    "label": "MS_DIMNet 单变量", "domain": "RadarCIKM", "channels": ["dBZ"], "history": 5,
                })
                self.assertEqual(report["risk_window"], {"start": 1, "end": 10, "region": "网格右上"})
                self.assertFalse(report["reused"])

            with TestClient(create_app(config, remote)) as client:
                login_operator(client)
                advanced = self.turn(client, conversation, "推进一帧")
                reply = self.wait_reply(client, conversation, advanced)
                self.assertEqual(reply["cutoff"], 6)
                self.assertEqual(reply["risk_status"], "持续关注")
                self.assertIn("9 个目标帧", reply["text"])
                self.assertIn("9 个目标帧", reply["forecast"]["comparison"])
                question = self.turn(client, conversation, "第 5 帧的风险")
                followup = self.wait_reply(client, conversation, question)
                self.assertIn("目标第 11 帧", followup["text"])
                self.assertEqual(followup["forecast"]["focus_lead"], 5)
                self.assertIn("起报后 30 分钟", followup["text"])
                self.assertTrue(followup["forecast"]["reused"])
                with client.app.state.store.connect() as db:
                    for turn_id in (first, question):
                        db.execute(
                            "UPDATE events SET payload = json_remove(payload, '$.forecast')"
                            " WHERE turn = ? AND kind = 'assistant'", (turn_id,),
                        )
                history = client.get(f"/api/conversations/{conversation}/events").json()["events"]
                old_replies = {event["turn_id"]: event for event in history if event["kind"] == "assistant"}
                self.assertEqual(old_replies[first]["forecast"]["cutoff"], 5)
                self.assertEqual(old_replies[first]["forecast"]["frame_interval_minutes"], 6)
                self.assertEqual(old_replies[first]["forecast"]["model_input"], report["model_input"])
                self.assertFalse(old_replies[first]["forecast"]["reused"])
                self.assertEqual(old_replies[question]["forecast"]["cutoff"], 6)
                self.assertEqual(old_replies[question]["forecast"]["focus_lead"], 5)
                self.assertEqual(old_replies[question]["text"], followup["text"])
                self.assertEqual(list(remote.submissions), [first, advanced])
                with client.app.state.store.connect() as db:
                    stored = db.execute(
                        "SELECT json_type(payload, '$.forecast') FROM events"
                        " WHERE turn = ? AND kind = 'assistant'", (first,),
                    ).fetchone()[0]
                    self.assertIsNone(stored)
                observed = self.turn(client, conversation, "查看第 5 帧实况")
                self.assertIn("实况为第 5 帧", self.wait_reply(client, conversation, observed)["text"])
                future = self.turn(client, conversation, "查看 +5 帧实况")
                self.assertIn("第 11 帧实况尚未到达", self.wait_reply(client, conversation, future)["text"])
                remote.broken = True
                failed = self.turn(client, conversation, "推进一帧")
                self.assertTrue(self.wait_reply(client, conversation, failed)["failed"])
                self.assertEqual(client.app.state.store.context(conversation)["cutoff"], 6)

                other = client.post("/api/conversations").json()["conversation_id"]
                remote.broken = False
                dual = self.turn(client, other, "用三变量外推 216 号事件")
                reply = self.wait_reply(client, other, dual)
                self.assertEqual((reply["model"], reply["cutoff"]), ("forecast_njucpol_dualpol", 10))
                self.assertIn("40 dBZ", reply["text"])
                context = client.app.state.store.context(other)
                context["cutoff"] = 20
                with client.app.state.store.connect() as db:
                    db.execute("UPDATE conversations SET context = ? WHERE id = ?", (json.dumps(context), other))
                end = self.turn(client, other, "推进一帧")
                self.assertIn("回放结束", self.wait_reply(client, other, end)["text"])
                self.assertNotIn(end, remote.submissions)

    def test_archived_knmi_forecast_keeps_original_provenance(self):
        with TemporaryDirectory() as directory:
            remote = TestTransport()
            config = settings(directory)
            with TestClient(create_app(config, remote)) as client:
                login_operator(client)
                conversation = client.post("/api/conversations").json()["conversation_id"]
                result = ForecastResult.model_validate(make_result("forecast_knmi_dbz", "KNMI-001", 6))
                context = {"model": result.model, "case_id": result.case_id, "cutoff": result.cutoff,
                           "result": result.model_dump(), "assessment": assess(result, None, False, config)}
                with client.app.state.store.connect() as db:
                    db.execute("UPDATE conversations SET context = ? WHERE id = ?", (json.dumps(context), conversation))
                question = self.turn(client, conversation, "未来一小时的回波会怎么变？")
                report = self.wait_reply(client, conversation, question)["forecast"]
                self.assertEqual((report["frame_interval_minutes"], len(report["frames"])), (5, 12))
                self.assertEqual(report["model_input"]["label"], "DiffCast–SimVP 单变量")
                advance = self.turn(client, conversation, "推进一帧")
                self.assertIn("已归档", self.wait_reply(client, conversation, advance)["text"])
                self.assertFalse(remote.submissions)

    def test_uncertain_submit_retries_same_id(self):
        with TemporaryDirectory() as directory:
            remote = TestTransport()
            remote.fail_once = True
            with TestClient(create_app(settings(directory), remote)) as client:
                login_operator(client)
                conversation = client.post("/api/conversations").json()["conversation_id"]
                turn = self.turn(client, conversation, "开始回放 CIKM-001")
                reply = self.wait_reply(client, conversation, turn)
                self.assertEqual(reply["job_id"], turn)
                self.assertEqual(list(remote.submissions), [turn])
                history = client.get(f"/api/conversations/{conversation}/events").json()["events"]
                self.assertIn("reconnecting", [event.get("status") for event in history])

    def test_natural_forecast_resolves_context_and_keeps_model_constraints(self):
        with TemporaryDirectory() as directory:
            remote = TestTransport()
            config = settings(directory)
            with TestClient(create_app(config, remote)) as client:
                login_operator(client)
                chat = client.post("/api/conversations").json()["conversation_id"]
                needs_case = self.turn(client, chat, "未来一小时可能有降雨吗？")
                reply = self.wait_reply(client, chat, needs_case)["text"]
                self.assertIn("要用哪个历史个例", reply)
                self.assertIn("MS_DIMNet", reply)
                self.assertIn("dBZ, KDP, ZDR", reply)
                self.assertFalse(remote.submissions)
                choice = self.turn(client, chat, "那就用双偏振")
                reply = self.wait_reply(client, chat, choice)["text"]
                self.assertIn("NJU-216-000", reply)
                self.assertNotIn("CIKM-001", reply)

            with TestClient(create_app(config, remote)) as client:
                login_operator(client)
                chosen = self.turn(client, chat, "就用 216 号")
                result = self.wait_reply(client, chat, chosen)
                self.assertEqual(result["model"], "forecast_njucpol_dualpol")
                self.assertIn("一小时", result["text"])
                self.assertIn("10 个预报帧", result["text"])
                self.assertEqual(result["forecast"]["frame_interval_minutes"], 6)
                self.assertEqual(result["forecast"]["model_input"], {
                    "label": "SARPolNet 双偏振", "domain": "NJU-CPOL", "channels": ["dBZ", "KDP", "ZDR"], "history": 10,
                })
                self.assertIn("60 分钟", result["forecast"]["scope"])
                self.assertIn("地面是否降雨", result["text"])
                events = client.get(f"/api/conversations/{chat}/events").json()["events"]
                routing = next(event for event in events if event.get("status") == "routing")
                self.assertIn("NJU-CPOL", routing["text"])
                self.assertIn("dBZ、KDP、ZDR", routing["text"])

                followup = self.turn(client, chat, "接下来半小时会不会下雨")
                reply = self.wait_reply(client, chat, followup)
                self.assertIn("30 分钟", reply["forecast"]["scope"])
                self.assertEqual(reply["forecast"]["case_id"], "NJU-216-000")
                self.assertIsNone(reply["forecast"]["focus_lead"])
                with client.app.state.store.connect() as db:
                    db.execute(
                        "UPDATE events SET payload = json_set(json_remove(payload, '$.forecast.frame_interval_minutes'),"
                        " '$.forecast.scope', ?) WHERE turn = ? AND kind = 'assistant'",
                        ("旧版帧间隔提示", followup),
                    )
                history = client.get(f"/api/conversations/{chat}/events").json()["events"]
                rebuilt = next(event["forecast"] for event in history
                               if event["turn_id"] == followup and event["kind"] == "assistant")
                self.assertEqual(rebuilt["frame_interval_minutes"], 6)
                self.assertIn("30 分钟", rebuilt["scope"])
                self.assertNotIn("旧版帧间隔提示", rebuilt["scope"])

                named_location = self.turn(client, chat, "南京未来一小时会不会下雨")
                reply = self.wait_reply(client, chat, named_location)["text"]
                self.assertIn("当地最新观测", reply)
                self.assertNotIn("起报于第", reply)

                multiple = self.turn(client, chat, "CIKM-001 和 NJU-216-000 未来一小时会下雨吗")
                self.assertIn("多个个例", self.wait_reply(client, chat, multiple)["text"])
                unknown = self.turn(client, chat, "CIKM-999 未来一小时会下雨吗")
                self.assertIn("尚未登记", self.wait_reply(client, chat, unknown)["text"])
                self.assertEqual(list(remote.submissions), [chosen])

                fresh = client.post("/api/conversations").json()["conversation_id"]
                ask = self.turn(client, fresh, "我只有反射率，接下来半小时会下雨吗")
                reply = self.wait_reply(client, fresh, ask)["text"]
                self.assertIn("CIKM-001", reply)
                self.assertNotIn("NJU-216-000", reply)
                incompatible = self.turn(client, fresh, "216 号")
                self.assertIn("不满足", self.wait_reply(client, fresh, incompatible)["text"])
                self.assertNotIn(incompatible, remote.submissions)
                selected = self.turn(client, fresh, "CIKM-001")
                result = self.wait_reply(client, fresh, selected)
                self.assertEqual(result["model"], "forecast_cikm_dbz")
                self.assertIn("10 个预报帧", result["text"])
                self.assertIn("归一化回波", result["text"])
                self.assertIn("30 分钟", result["text"])


if __name__ == "__main__":
    unittest.main()
