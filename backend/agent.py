from datetime import datetime, timezone
import logging
import re
from typing import TypedDict

from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError

from worker.registry import ARCHIVED_CASES, ARCHIVED_MODELS, CASES, MODELS, REPORT_MODELS, compatible, validate_window

from .assessment import REVIEWS, ForecastResult, assess, forecast_heading, forecast_presentation, reply_from_facts
from .llm import Intent, local_intent
from . import duty, beijing
from .remote import RemoteUnavailable


log = logging.getLogger(__name__)
ARCHIVED_REPLAY = "KNMI 个例已归档，可查看历史预报。发起新的单变量回放请使用 MS_DIMNet 的 CIKM-001 等个例。"

HELP = (
    "可以直接问“未来一小时可能有降雨吗”或“接下来强回波会增强吗”。"
    "有当前回放时，我会依据最新一次预报回答；否则先请你选一个历史个例。"
    "随后可以说“推进一帧”更新观测与预报。"
)


class ForecastToolInput(BaseModel):
    case_id: str = Field(description="登记的历史雷达个例编号")
    cutoff: int = Field(ge=1, description="当前已到达的最后一帧，从 1 开始")


def model_skill(model_id, job_id, transport, threshold):
    model = MODELS[model_id]

    def forecast(case_id: str, cutoff: int):
        validate_window(model_id, case_id, cutoff)
        return transport.submit(job_id, model_id, case_id, cutoff, threshold)

    return StructuredTool.from_function(
        forecast, name=model_id, args_schema=ForecastToolInput,
        description=(
            f'{model["description"]} 输入 {model["history"]} 帧，其变量为 '
            f'{", ".join(model["channels"])}。输出 {model["horizon"]} 帧 {model["unit"]}。'
        ),
    )


class TurnState(TypedDict, total=False):
    stage: str
    turn: dict
    context: dict
    intent: dict
    remote_result: dict
    task: dict | None
    outcome: dict


def case_list(model_id=None):
    return "、".join(
        case_id for case_id, case in CASES.items()
        if model_id is None or compatible(case, MODELS[model_id])
    )


def model_guidance(model_id=None):
    return "\n\n".join(
        f'{model["label"]} · {model["domain"]} 的 {model["history"]} 帧 {", ".join(model["channels"])}'
        f' → {model["horizon"]} 帧{model["unit"]}。{model["description"]} 可选 {case_list(key)}。'
        for key, model in MODELS.items() if model_id is None or key == model_id
    )


def route_reason(model):
    variables = "、".join(model["channels"])
    return f'该个例是 {model["domain"]} 数据，提供 {model["history"]} 帧 {variables}，可外推 {model["horizon"]} 帧{model["unit"]}。'


def display_names(event):
    """Normalize generated fields without rewriting the stored user text or operator notes."""
    if event["kind"] == "user":
        return
    def rename(text):
        return re.sub(r"(?<![A-Za-z0-9])Work2(?![A-Za-z0-9])", "SARPolNet", text)
    for obj in (event, event.get("forecast") or {}, event.get("duty") or {}):
        for key in ("version", "scope", "label"):
            if obj.get(key):
                obj[key] = rename(obj[key])
        if obj.get("model_input"):
            obj["model_input"]["label"] = rename(obj["model_input"]["label"])
        for key in ("text", "draft", "handover"):
            if obj.get(key):
                generated, sep, notes = obj[key].partition("人工记录：")
                obj[key] = rename(generated) + sep + notes


class Agent:
    def __init__(self, store, settings, analyst, transport, checkpointer, weather):
        self.ops = None
        self.store = store
        self.settings = settings
        self.analyst = analyst
        self.transport = transport
        self.checkpointer = checkpointer
        self.weather = weather
        graph = StateGraph(TurnState)
        graph.add_node("parse_intent", self.parse_intent)
        graph.add_node("route", self.route)
        graph.add_node("call_cikm", self.run_skill("forecast_cikm_dbz"))
        graph.add_node("call_sarpolnet", self.run_skill("forecast_njucpol_dualpol"))
        graph.add_node("assessment", self.assessment)
        graph.add_conditional_edges(START, self.entry, {
            "new": "parse_intent", "cikm": "call_cikm", "sarpolnet": "call_sarpolnet", "result": "assessment",
        })
        graph.add_edge("parse_intent", "route")
        for node in ("route", "call_cikm", "call_sarpolnet", "assessment"):
            graph.add_edge(node, END)
        self.graph = graph.compile(checkpointer=checkpointer)

    def events(self, conversation, after):
        events = self.store.events(conversation, after)
        for event in events:
            if event["kind"] != "assistant" or (event.get("forecast") or {}).get("frame_interval_minutes"):
                continue
            if not event["text"].startswith("历史回放风险提示 · "):
                continue
            try:
                card = self.legacy_forecast(conversation, event)
                if card is not None:
                    event["forecast"] = card
            except (KeyError, TypeError, ValueError):
                log.warning("Historical forecast evidence unavailable for %s", event["turn_id"])
        for event in events:
            display_names(event)
        return events

    def legacy_forecast(self, conversation, event):
        checkpoint = self.checkpointer.get_tuple({"configurable": {"thread_id": event["turn_id"]}})
        if checkpoint is None:
            return None
        state = checkpoint.checkpoint["channel_values"]
        turn, outcome = state.get("turn", {}), state.get("outcome", {})
        if turn.get("conversation") != conversation or outcome.get("reply") != event["text"]:
            return None

        reused = state.get("stage") == "new"
        context = state.get("context", {}) if reused else outcome.get("context", {})
        result = ForecastResult.model_validate(context.get("result"))
        if event["text"].partition("\n")[0] != forecast_heading(result):
            return None

        question = turn.get("work", {}).get("question") if not reused else None
        intent = local_intent(turn["text"])
        if question is None and intent.action == "forecast":
            question = {"topic": intent.topic, "minutes": intent.minutes, "lead": intent.lead}
        lead = question.get("lead") if question else intent.lead
        recommendation = next(
            (review for review in REVIEWS.values() if event["text"].rstrip().endswith(review)),
            REVIEWS["next_frame"],
        )
        return forecast_presentation(context["assessment"], result, lead, recommendation, question, reused=reused)

    @staticmethod
    def entry(state):
        if state["stage"] == "submit":
            return "cikm" if state["turn"]["work"]["model"] == "forecast_cikm_dbz" else "sarpolnet"
        return state["stage"]

    def parse_intent(self, state):
        context = state["context"]
        text = state["turn"]["text"]
        if context.get("mode") == "beijing":
            return {"intent":{"action":"beijing"}}
        if context.get("mode") == "live":
            return {"intent": {"action": "live_weather"}}
        if context.get("weather", {}).get("pending"):
            radar = local_intent(text)
            if not (radar.case_id or radar.action in {"advance", "list_cases", "observation", "status"}):
                return {"intent": {"action": "live_weather"}}
        radar = local_intent(text.partition("备注")[0])
        task = duty.request(text, context)
        if not task and context.get("pending_duty") and radar.case_id:
            task = context["pending_duty"]
            radar.model = radar.model or task.get("requested_model")
        if not task and context.get("duty") and radar.action == "help" and hasattr(self.analyst, "plan_duty"):
            task = self.analyst.plan_duty(text, context["duty"])
        if radar.action == "advance" and context.get("duty") and not task:
            task = duty.request("推进一帧", context)
        if not task and radar.case_id and radar.model and radar.action == "begin":
            return {"intent": radar.model_dump()}
        if task and not radar.live:
            return {"intent": radar.model_dump(), "task": task}
        intent = self.analyst.interpret(text, {
            key: context[key] for key in ("case_id", "model", "cutoff", "pending_forecast") if key in context
        })
        return {"intent": intent.model_dump()}

    def respond_to_weather(self, state):
        context, turn = state["context"], state["turn"]
        weather_state = context.get("weather", {})
        intent = self.analyst.interpret_weather(turn["text"], weather_state.get("pending"))
        reply, updated, data = self.weather.respond(intent, weather_state, datetime.fromtimestamp(turn["created"], timezone.utc))
        outcome = {"reply": reply, "context": {**context, "weather": updated}}
        if data:
            outcome["weather"] = data
        return {"outcome": outcome}

    def route(self, state):
        if state["intent"]["action"] == "beijing":
            if self.ops:
                try:
                    reply = self.ops.answer(state["turn"],self.analyst)
                except RemoteUnavailable:
                    reply = "远程业务查询暂不可用，请稍后重试。"
                if reply:
                    return {"outcome":{"reply":reply}}
            return {"outcome":beijing.plan(state["turn"]["text"],state["context"],self.settings,self.analyst)}
        if state["intent"]["action"] == "live_weather":
            return self.respond_to_weather(state)
        intent = Intent.model_validate(state["intent"])
        context = state["context"]
        text = state["turn"]["text"]
        model_id = intent.model
        active_case = context.get("case_id")
        pending = context.get("pending_forecast")

        if intent.action == "forecast" and intent.live:
            if self.weather.configured:
                return self.respond_to_weather(state)
            return {"outcome": {
                "reply": "这个工作台使用登记的历史雷达个例。判断你所问地点的实时天气需要当地最新观测和预报。"
                         "如果想用历史数据演练，可以选一个个例。\n\n" + model_guidance(model_id),
                "context": {key: value for key, value in context.items() if key != "pending_forecast"},
            }}

        task = state.get("task")
        if task:
            if "error" in task:
                return {"outcome": {"reply": task["error"]}}
            if intent.ambiguous_case or (not intent.case_id and not active_case):
                return {"outcome": {"reply": "请选择一个演练个例。" + case_list(model_id),
                                    "context": {**context, "pending_duty": {**task, "requested_model": model_id}}}}
            if intent.action != "advance":
                if active_case and (not intent.case_id or intent.case_id == active_case) and (
                    not model_id or model_id == context.get("model")
                ) and "重新" not in text.partition("备注")[0]:
                    return {"outcome": duty.respond(context, task, self.settings, self.analyst, text)}
                if active_case and not intent.case_id and model_id and model_id != context["model"]:
                    return {"outcome": {"reply": f"当前个例不兼容。可选择 {case_list(model_id)}。",
                                        "context": {**context, "pending_duty": {**task, "requested_model": model_id}}}}
                intent.case_id = intent.case_id or active_case
                intent.action = "begin"
                if intent.case_id != active_case and (task.get("mark") or task.get("confirm")):
                    return {"outcome": {"reply": "请先开始对应个例，再进行标记或交班。"}}

        question = None
        if intent.action == "forecast":
            question = {"text": text, "topic": intent.topic or "echo", "minutes": intent.minutes, "lead": intent.lead}
        elif pending and intent.action == "begin":
            question = pending["question"]
            model_id = model_id or pending.get("model")

        if question is not None:
            use_active = active_case and (model_id is None or model_id == context.get("model"))
            case_id = intent.case_id or (active_case if use_active else None)
            if not intent.ambiguous_case and case_id in ARCHIVED_CASES and (case_id != active_case or not use_active):
                return {"outcome": {"reply": ARCHIVED_REPLAY}}
            if intent.ambiguous_case or (case_id not in CASES and case_id not in ARCHIVED_CASES):
                reason = "这条消息提到了多个个例，请选其中一个。" if intent.ambiguous_case else (
                    f"个例 {case_id} 尚未登记，请改用以下个例。" if case_id else
                    "要用哪个历史个例来研判？可以直接回复个例号。"
                )
                return {"outcome": {
                    "reply": f"{reason}\n\n{model_guidance(model_id)}",
                    "context": {**context, "pending_forecast": {"question": question, "model": model_id}},
                }}
            if case_id == active_case and (model_id is None or model_id == context["model"]):
                result = ForecastResult.model_validate(context["result"])
                answer = reply_from_facts(
                    context["assessment"], result, question["text"], question.get("lead"), self.analyst, question,
                    reused=True,
                )
                return {"outcome": {
                    **answer,
                    "context": {key: value for key, value in context.items() if key != "pending_forecast"},
                }}
            intent.case_id = case_id

        if intent.action == "help":
            return {"outcome": {"reply": f"{HELP}\n\n{model_guidance(model_id)}"}}
        if intent.action == "list_cases":
            return {"outcome": {"reply": f"可回放个例 · {case_list(model_id)}。\n\n发送“开始回放”加个例编号即可起报。"}}
        if intent.action in {"status", "result", "observation"}:
            if not active_case:
                return {"outcome": {"reply": "当前会话还没有完成的预报。请选择一个已登记的个例开始回放。"}}
            if intent.action == "status":
                return {"outcome": {"reply": f'{context["case_id"]} 已起报至第 {context["cutoff"]} 帧。最近完成的任务为 {context["job_id"]}。'}}
            if intent.case_id and intent.case_id != context["case_id"]:
                return {"outcome": {"reply": f'当前对话的最新研判属于 {context["case_id"]}。可在聊天记录中查看此前个例。'}}
            result = ForecastResult.model_validate(context["result"])
            if intent.action == "observation":
                frame = result.cutoff + intent.lead if intent.lead else intent.observation_frame or result.cutoff
                if frame > result.cutoff:
                    reply = f"模拟时间停在第 {result.cutoff} 帧。第 {frame} 帧实况尚未到达，推进观测后可复盘。"
                else:
                    note = context.get("observations", {}).get(str(frame))
                    if frame == result.cutoff:
                        note = context["assessment"]["facts"].get("observed")
                    reply = (
                        f"历史回放实况 · {result.case_id}\n\n{note}" if note else
                        f"第 {frame} 帧尚无独立记录的观测统计。可查询当前起报帧或已逐帧推进的实况。"
                    )
                return {"outcome": {"reply": reply}}
            return {"outcome": reply_from_facts(
                context["assessment"], result, text, intent.lead, self.analyst, reused=True,
            )}

        if intent.action == "advance":
            if not active_case:
                return {"outcome": {"reply": "请先开始回放一个个例，再推进观测。"}}
            if intent.case_id and intent.case_id != context["case_id"]:
                return {"outcome": {"reply": f'当前正在回放 {context["case_id"]}。如需切换，请说“开始回放”并指定新个例。'}}
            case_id = context["case_id"]
            cutoff = context["cutoff"] + 1
        else:
            case_id = intent.case_id
            cutoff = None
        if case_id in ARCHIVED_CASES:
            return {"outcome": {"reply": ARCHIVED_REPLAY}}
        if case_id not in CASES:
            return {"outcome": {"reply": f"请指定一个历史个例。当前可选 {case_list(model_id)}。"}}

        case = CASES[case_id]
        eligible = [name for name, model in MODELS.items() if compatible(case, model)]
        if model_id is None and len(eligible) == 1:
            model_id = eligible[0]
        if model_id not in eligible:
            if model_id:
                choice = f'可用 {MODELS[model_id]["label"]} 的个例有 {case_list(model_id)}。'
                explanation = f'{case_id} 的数据域或变量不满足该模型的要求。{choice}'
            else:
                required = next((m["channels"] for m in MODELS.values() if m["domain"] == case["domain"]), [])
                missing = [x for x in required if x not in case["channels"]]
                explanation = (f"{case_id} 缺少 {'、'.join(missing)}，无法提交推理。" if missing else
                               f"{case_id} 没有唯一兼容的模型。请重新选择个例或明确模型。")
            return {"outcome": {
                "reply": explanation,
                **({"context": {**context, "pending_forecast": {"question": question, "model": model_id}}}
                   if question is not None else {}),
            }}
        if cutoff is None:
            cutoff = MODELS[model_id]["history"]
        if cutoff > case["frames"]:
            return {"outcome": {"reply": f"{case_id} 已到达第 {case['frames']} 帧，回放结束。你可以复核最近一次研判或切换个例。"}}
        return {"outcome": {"plan": {
            "case_id": case_id, "cutoff": cutoff, "model": model_id,
            "threshold_dbz": self.settings.threshold_dbz, "restart": intent.action != "advance",
            "question": question, "task": task,
        }}}

    def run_skill(self, model_id):
        def run(state):
            turn = state["turn"]
            work = turn["work"]
            skill = model_skill(model_id, turn["id"], self.transport, work["threshold_dbz"])
            return {"outcome": skill.invoke({"case_id": work["case_id"], "cutoff": work["cutoff"]})}
        return run

    def assessment(self, state):
        work = state["turn"]["work"]
        context = state["context"]
        result = ForecastResult.model_validate(state["remote_result"])
        for key in ("model", "case_id", "cutoff"):
            if getattr(result, key) != work[key]:
                raise ValueError(f"unexpected result identity: {key}")
        model = REPORT_MODELS[result.model]
        bj = result.case_id == beijing.CASE
        if bj:
            model = {**model,"unit":"dBZ"}
        if (result.horizon, result.version, result.unit) != (model["horizon"], model["version"], model["unit"]):
            raise ValueError("unexpected model version or output contract")
        if result.unit == "dBZ" and result.threshold != work["threshold_dbz"]:
            raise ValueError("unexpected remote threshold")
        continues = not work["restart"] and context.get("case_id") == result.case_id
        previous = ForecastResult.model_validate(context["result"]) if continues else None
        was_active = continues and context["assessment"]["active"]
        evidence = assess(result, previous, was_active, self.settings)
        observations = dict(context.get("observations", {})) if continues else {}
        if "observed" in evidence["facts"]:
            observations[str(result.cutoff)] = evidence["facts"]["observed"].replace("最新观测是", "实况为")
        question = work.get("question")
        updated = {
            "job_id": work.get("source",state["turn"]["id"]), "case_id": result.case_id, "model": result.model,
            "cutoff": result.cutoff, "result": result.model_dump(), "assessment": evidence,
            "observations": observations,
        }
        if bj:
            updated["mode"]="beijing"
        if result.grid:
            zone_obs = dict(context.get("zone_obs", {})) if continues else {}
            zone_obs[str(result.cutoff)] = {
                z: duty.sample(result.grid[0]["zones"][z], result.threshold)["rate"] for z in duty.ZONES
            }
            updated["zone_obs"] = zone_obs
            if previous and previous.grid:
                updated["previous"] = context["result"]
                updated["previous_job"] = context["job_id"]
        if continues and context.get("duty") and not work.get("task"):
            work = {**work, "task": duty.request("推进一帧", context)}
        if work.get("task"):
            if continues and context.get("duty"):
                updated["duty"] = context["duty"]
            responder = beijing.respond if bj else duty.respond
            answer = responder(updated, work["task"], self.settings, self.analyst, state["turn"]["text"], True)
        else:
            answer = reply_from_facts(
                evidence, result, question["text"] if question else state["turn"]["text"],
                question.get("lead") if question else None, self.analyst, question,
            )
        return {"outcome": {
            "context": updated, **answer,
            "details": {
                "risk_status": evidence["status"], "rule_version": evidence["rule_version"],
                "job_id": work.get("source",state["turn"]["id"]), "case_id": result.case_id, "cutoff": result.cutoff,
                "model": result.model, "version": result.version, "elapsed_seconds": result.elapsed_seconds,
            },
        }}

    def _invoke(self, turn, stage, **state):
        return self.graph.invoke(
            {"stage": stage, "turn": turn, "context": self.store.context(turn["conversation"]), **state},
            config={"configurable": {"thread_id": turn["id"]}},
        )["outcome"]

    def _tick(self, turn):
        phase, work = turn["phase"], turn["work"]
        if phase == "new":
            outcome = self._invoke(turn, "new")
            if "plan" in outcome:
                plan = outcome["plan"]
                model = MODELS[plan["model"]]
                self.store.progress(
                    turn, "submit", plan, "routing",
                    (f'北京 {beijing.stamp(plan["cutoff"])} · {model["label"]} · 读取 {model["history"]} 帧 BJXCN 观测。'
                     if plan["case_id"] == beijing.CASE else f'已为 {plan["case_id"]} 选择 {model["label"]}。{route_reason(model)}'),
                )
            else:
                self.store.finish(
                    turn, outcome["reply"], outcome.get("context"), llm=outcome.get("llm", False),
                    **{key: outcome[key] for key in ("forecast", "weather", "duty", "handover") if key in outcome},
                )
            return

        if phase == "submit":
            if work["model"] in ARCHIVED_MODELS:
                self.store.finish(turn, ARCHIVED_REPLAY, failed=True)
                return
            if self.ops and work["case_id"]==beijing.CASE:
                source = self.ops.reuse(turn,work)
                if source:
                    self.store.progress(turn,"cached",{**work,"source":source},"cached","同模型同起报时间，复用已有任务 "+source)
                    return
            response = self._invoke(turn, "submit")
        elif phase=="cached":
            response = self.transport.status(work["source"])
            if response.get("job_id")!=work["source"]:
                raise ValueError("unexpected source")
            if response["status"] in ("failed","missing"):
                self.store.finish(turn,"来源任务不可用，请重新起报。",failed=True)
                return
            if response["status"]!="succeeded":
                self.store.progress(turn,"cached",work,"cached",delay=2)
                return
            response["job_id"]=turn["id"]
        else:
            response = self.transport.status(turn["id"])
        if response.get("job_id") != turn["id"]:
            raise ValueError("unexpected remote job id")
        status = response["status"]
        if status == "succeeded":
            outcome = self._invoke(turn, "result", remote_result=response["result"])
            self.store.finish(
                turn, outcome["reply"], outcome["context"], llm=outcome["llm"],
                **{k: outcome[k] for k in ("forecast", "duty") if k in outcome}, **outcome["details"],
            )
        elif status == "failed":
            why = "推理超时" if response.get("error") == "inference_timeout" else "远程推理失败"
            self.store.finish(turn, f"{why}。回放仍停在上次已确认的观测帧。任务编号 {turn['id']}。", failed=True)
        elif status in {"queued", "running"}:
            label = "远程任务正在等待 GPU。" if status == "queued" else "GPU 正在加载模型或执行推理。"
            self.store.progress(turn, "pending", work, status, label, delay=2)
        elif status == "missing":
            self.store.progress(turn, "submit", work, "reconnecting", "正在恢复远程任务。", delay=3)
        else:
            raise ValueError("unexpected remote status")

    def cycle(self):
        for turn in self.store.ready():
            try:
                self._tick(turn)
            except RemoteUnavailable:
                self.store.progress(
                    turn, turn["phase"], turn["work"], "reconnecting",
                    "SSH 暂时不可用，系统会用原任务编号重试。", delay=8,
                )
            except (KeyError, ValueError, ValidationError):
                log.exception("Invalid turn data for %s", turn["id"])
                self.store.finish(turn, f"任务数据校验失败。任务编号 {turn['id']}。", failed=True)
