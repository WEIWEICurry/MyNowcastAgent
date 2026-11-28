import logging
from typing import TypedDict

from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError

from worker.registry import CASES, MODELS, compatible, validate_window

from .assessment import ForecastResult, assess, reply_from_facts
from .llm import Intent
from .remote import RemoteUnavailable


log = logging.getLogger(__name__)

HELP = (
    "我可以用历史雷达回放模拟逐帧监测。说“有哪些可用个例”查看范围，"
    "用“开始回放 KNMI-001”或“用三变量外推 216 号事件”起报。"
    "随后可以说“推进一帧”“第 5 帧的风险”或“查看最新观测”。\n\n"
    "DiffCast 使用 6 帧单变量观测，输出 12 帧归一化回波。Work2 使用 10 帧双偏振观测，输出 10 帧 dBZ。"
    "两者拥有各自的观测数据域。"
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
    outcome: dict


def case_list(model_id=None):
    return "、".join(
        case_id for case_id, case in CASES.items()
        if model_id is None or compatible(case, MODELS[model_id])
    )


class Agent:
    def __init__(self, store, settings, analyst, transport, checkpointer):
        self.store = store
        self.settings = settings
        self.analyst = analyst
        self.transport = transport
        graph = StateGraph(TurnState)
        graph.add_node("parse_intent", self.parse_intent)
        graph.add_node("route", self.route)
        graph.add_node("call_knmi", self.run_skill("forecast_knmi_dbz"))
        graph.add_node("call_work2", self.run_skill("forecast_njucpol_dualpol"))
        graph.add_node("assessment", self.assessment)
        graph.add_conditional_edges(START, self.entry, {
            "new": "parse_intent", "knmi": "call_knmi", "work2": "call_work2", "result": "assessment",
        })
        graph.add_edge("parse_intent", "route")
        for node in ("route", "call_knmi", "call_work2", "assessment"):
            graph.add_edge(node, END)
        self.graph = graph.compile(checkpointer=checkpointer)

    @staticmethod
    def entry(state):
        if state["stage"] == "submit":
            return "knmi" if state["turn"]["work"]["model"] == "forecast_knmi_dbz" else "work2"
        return state["stage"]

    def parse_intent(self, state):
        context = state["context"]
        intent = self.analyst.interpret(state["turn"]["text"], {
            key: context[key] for key in ("case_id", "model", "cutoff") if key in context
        })
        return {"intent": intent.model_dump()}

    def route(self, state):
        intent = Intent.model_validate(state["intent"])
        context = state["context"]
        text = state["turn"]["text"]
        model_id = intent.model
        if intent.action == "help":
            return {"outcome": {"reply": HELP}}
        if intent.action == "list_cases":
            return {"outcome": {"reply": f"可回放个例 · {case_list(model_id)}。\n\n发送“开始回放”加个例编号即可起报。"}}
        if intent.action in {"status", "result", "observation"}:
            if not context:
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
            reply, used_llm = reply_from_facts(context["assessment"], result, text, intent.lead, self.analyst)
            return {"outcome": {"reply": reply, "llm": used_llm}}

        if intent.action == "advance":
            if not context:
                return {"outcome": {"reply": "请先开始回放一个个例，再推进观测。"}}
            if intent.case_id and intent.case_id != context["case_id"]:
                return {"outcome": {"reply": f'当前正在回放 {context["case_id"]}。如需切换，请说“开始回放”并指定新个例。'}}
            case_id = context["case_id"]
            cutoff = context["cutoff"] + 1
        else:
            case_id = intent.case_id
            cutoff = None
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
                explanation = f"{case_id} 没有唯一兼容的模型。请重新选择个例或明确模型。"
            return {"outcome": {"reply": explanation}}
        if cutoff is None:
            cutoff = MODELS[model_id]["history"]
        if cutoff > case["frames"]:
            return {"outcome": {"reply": f"{case_id} 已到达第 {case['frames']} 帧，回放结束。你可以复核最近一次研判或切换个例。"}}
        return {"outcome": {"plan": {
            "case_id": case_id, "cutoff": cutoff, "model": model_id,
            "threshold_dbz": self.settings.threshold_dbz, "restart": intent.action == "begin",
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
        model = MODELS[result.model]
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
        reply, used_llm = reply_from_facts(evidence, result, state["turn"]["text"], None, self.analyst)
        return {"outcome": {
            "reply": reply, "llm": used_llm,
            "context": {
                "job_id": state["turn"]["id"], "case_id": result.case_id, "model": result.model,
                "cutoff": result.cutoff, "result": result.model_dump(), "assessment": evidence,
                "observations": observations,
            },
            "details": {
                "risk_status": evidence["status"], "rule_version": evidence["rule_version"],
                "job_id": state["turn"]["id"], "case_id": result.case_id, "cutoff": result.cutoff,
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
                label = MODELS[plan["model"]]["label"]
                self.store.progress(turn, "submit", plan, "routing", f'已为 {plan["case_id"]} 选择 {label}。')
            else:
                self.store.finish(turn, outcome["reply"], llm=outcome.get("llm", False))
            return

        if phase == "submit":
            response = self._invoke(turn, "submit")
        else:
            response = self.transport.status(turn["id"])
        if response.get("job_id") != turn["id"]:
            raise ValueError("unexpected remote job id")
        status = response["status"]
        if status == "succeeded":
            outcome = self._invoke(turn, "result", remote_result=response["result"])
            self.store.finish(turn, outcome["reply"], outcome["context"], llm=outcome["llm"], **outcome["details"])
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
