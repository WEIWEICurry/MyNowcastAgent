import json
import logging
import re
from typing import Literal
from urllib.parse import urlsplit

from openai import OpenAI, OpenAIError
from pydantic import BaseModel, Field, ValidationError

from worker.registry import CASES, MODELS

from .prompts import ASSESS, INTENT, SYSTEM, WEATHER_SYSTEM
from .weather_intent import WeatherIntent, local_weather_intent


log = logging.getLogger(__name__)
CASE_REFERENCE = re.compile(r"(?<![a-z0-9-])(?:(?:knmi|cikm)-\d+|nju-\d+(?:-\d+)?)(?![a-z0-9-])")


class Intent(BaseModel):
    action: Literal["list_cases", "begin", "advance", "forecast", "status", "result", "observation", "help"]
    case_id: str | None = None
    model: Literal["forecast_cikm_dbz", "forecast_njucpol_dualpol"] | None = None
    lead: int | None = Field(default=None, ge=1, le=12)
    observation_frame: int | None = Field(default=None, ge=1, le=20)
    topic: Literal["rain", "echo"] | None = None
    minutes: int | None = Field(default=None, ge=1, le=1440)
    live: bool = False
    ambiguous_case: bool = False


class DutyPlan(BaseModel):
    operation: Literal["rank", "inspect", "draft", "intensity", "peak", "trend", "revision", "verify", "other"]
    minutes: int | None = Field(default=None, ge=1, le=1440)
    limit: int | None = Field(default=None, ge=1, le=9)
    zone: str | None = Field(default=None, pattern="^[ABC][123]$")
    position: int | None = Field(default=None, ge=1, le=9)


class BusinessIntent(BaseModel):
    tool: Literal["风险事件","历史预报","雷达资料","路网清单","模型状态","业务交班","其他"]


class EvidenceSelection(BaseModel):
    evidence_ids: list[str] = Field(max_length=4)
    review: Literal["next_frame", "affected_grid", "aligned_forecast"]


def case_candidates(text):
    candidates = {match[0].upper() for match in CASE_REFERENCE.finditer(text)}
    for case_id, case in CASES.items():
        if re.search(re.escape(case["source"].lower()) + r"(?!\d)", text):
            candidates.add(case_id)
        if case["domain"] == "RadarCIKM":
            index = int(case_id.split("-")[1])
            alias = (str(index), "一二三"[index - 1])
            if re.search(r"(?:radar)?cikm\s*(?:的)?\s*第?\s*(?:" + "|".join(alias) + r")\s*(?:号|个|$)", text):
                candidates.add(case_id)
        elif re.search(r"(?<!\d)" + case_id.split("-")[1] + r"\s*(?:号|(?:号\s*)?(?:个例|事件))", text):
            candidates.add(case_id)
    return candidates


def requested_minutes(text):
    match = re.search(r"(?<!\d)(\d{1,4}|[一二两三四五六七八九十]+)\s*(?:个\s*)?(小时|钟头|分钟|h\b)", text)
    if match:
        number, unit = match.groups()
        if number.isdecimal():
            amount = int(number)
        else:
            digits = {word: i for i, word in enumerate("零一二三四五六七八九")}
            digits["两"] = 2
            if len(number) == 1 and number in digits:
                amount = digits[number]
            elif re.fullmatch(r"[一二两三四五六七八九]?十[一二两三四五六七八九]?", number):
                tens, ones = number.split("十")
                amount = 10 * (digits[tens] if tens else 1) + digits.get(ones, 0)
            else:
                return None
        value = amount if unit == "分钟" else amount * 60
        if unit != "分钟" and re.search(r"小时\s*半", text):
            value += 30
        return value if 1 <= value <= 1440 else None
    match = re.search(r"([一二两三1-3])个半小时", text)
    if match:
        return {"一": 90, "二": 150, "两": 150, "三": 210, "1": 90, "2": 150, "3": 210}[match[1]]
    return 30 if "半小时" in text or "半个小时" in text else None


def local_intent(message):
    text = message.lower()
    candidates = case_candidates(text)
    case_id = next(iter(candidates)) if len(candidates) == 1 else None
    model = None
    if re.search(r"双偏振|三变量|多变量|sar[ _-]?pol[ _-]?net|work2|forecast_njucpol_dualpol|kdp.{0,10}zdr|nju[- ]?cpol", text):
        model = "forecast_njucpol_dualpol"
    if re.search(r"单变量|ms[ _-]?dimnet|forecast_cikm_dbz|(?:只用|只有|仅有|仅用|只拿到)\s*(?:dbz|反射率)|反射率单通道|cikm(?!-)", text):
        model = "forecast_cikm_dbz" if model is None else None
    minutes = requested_minutes(text)
    rain = re.search(r"降水|降雨|下雨|有雨|没雨|雨量|雨势|雨停|停雨|雨会|雨变|雨.{0,6}(?:持续|继续|停|还下)|[大小暴阵雷]雨|带伞|淋雨", text)
    future = minutes or re.search(
        r"未来|接下来|后续|过会|待会|之后|会不会|会有|可能|是否|预计|还会|要下|啥时候|什么时候|多久|走势|趋势|增强|减弱|持续", text
    )
    echo = re.search(r"回波|反射率|雷达|强回波", text)
    place = re.search(
        r"南京|北京|上海|广州|深圳|杭州|武汉|成都|重庆|西安|苏州|天津|"
        r"[\u4e00-\u9fff]{2,8}(?:市|县|镇|机场)\s*(?:的)?\s*(?:未来|接下来|过会|今天|今晚|明天|现在|目前|会|下雨|降雨)", text
    )
    explicit_live = re.search(r"实时|实际天气|现实中|我这[里边儿]?|我所在", text)
    replay = re.search(r"回放|历史个例|该个例|这个个例", text)
    live = bool(explicit_live or (not replay and (place or (
        not candidates and re.search(r"当地|本地|今天|今晚|明天|出门|下班|带伞", text)
    ))))
    frame_match = re.search(r"(第|\+)\s*(\d{1,2})\s*帧", text)
    frame = int(frame_match[2]) if frame_match else None
    lead = frame if frame and frame <= 12 else None
    observation_frame = None
    if re.search(r"(?:可用|列出|有哪些|查看|列举).*个例|个例列表", text):
        action = "list_cases"
    elif re.search(r"任务.*(?:进度|状态)|跑完了|还要多久", text):
        action = "status"
    elif re.search(r"区别|什么场景|适用场景|怎么选模型|模型怎么选", text):
        action = "help"
    elif re.search(r"(?:推进|前进|下一|再来)(?:到)?\s*(?:一|1)?\s*帧", text):
        action = "advance"
    elif re.search(r"实况|最新观测|回看观测", text):
        action = "observation"
        if frame_match and frame_match[1] == "第":
            observation_frame = frame if 1 <= frame <= 20 else None
            lead = None
    elif (rain and (future or live or re.search(r"有雨|下雨|雨势|降雨吗|降水吗", text))) or (echo and future) or (
        (future or live) and "天气" in text
    ):
        action = "forecast"
    elif lead or re.search(r"为什么|风险变化|研判|上次|总结|复核|预测结果", text):
        action = "result"
    elif re.search(r"怎么|如何|区别|为什么|支持|介绍|是什么", text):
        action = "help"
    elif case_id or re.search(r"回放|起报|外推|开始监测|^开始", text) or (
        model and re.fullmatch(r"(?:那就|就)?(?:先)?(?:选|用)?\s*(?:双偏振|三变量|单变量|sar[ _-]?pol[ _-]?net|work2|ms[ _-]?dimnet)(?:那个|模型)?[吧。！! ]*", text)
    ):
        action = "begin"
    else:
        action = "help"
    return Intent(
        action=action, case_id=case_id, model=model, lead=lead, observation_frame=observation_frame,
        topic=("rain" if rain or "天气" in text else "echo") if action == "forecast" else None,
        minutes=minutes if action == "forecast" else None, live=live if action == "forecast" else False,
        ambiguous_case=len(candidates) > 1,
    )


class Analyst:
    def __init__(self, settings):
        self.model = settings.api_model
        self.extra_body = (
            {"thinking": {"type": "disabled"}}
            if urlsplit(settings.api_base or "").hostname == "api.deepseek.com" else None
        )
        self.client = (
            OpenAI(api_key=settings.api_key, base_url=settings.api_base, timeout=16, max_retries=0)
            if settings.llm_configured else None
        )

    def _call(self, name, contract, instruction, payload, *, system=SYSTEM):
        if self.client is None:
            return None
        tool = {"name": name, "description": instruction, "parameters": contract.model_json_schema()}
        try:
            decision = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": f"{system}\n{instruction}"},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                tools=[{"type": "function", "function": tool}],
                tool_choice={"type": "function", "function": {"name": name}},
                extra_body=self.extra_body,
                max_tokens=300,
            )
            for call in decision.choices[0].message.tool_calls or []:
                if call.type == "function" and call.function.name == name:
                    return contract.model_validate_json(call.function.arguments)
        except (OpenAIError, ValidationError, IndexError, AttributeError) as error:
            log.warning("LLM %s unavailable (%s)", name, type(error).__name__)
        return None

    def interpret(self, text, current):
        fallback = local_intent(text)
        if fallback.action == "observation" or fallback.live or (
            current.get("pending_forecast") and fallback.action == "begin" and (fallback.case_id or fallback.model)
        ):
            return fallback
        result = self._call("interpret_request", Intent, INTENT, {
            "message": text, "latest": current,
            "cases": {key: case["domain"] for key, case in CASES.items()},
            "models": {key: model["description"] for key, model in MODELS.items()},
        })
        if result is None or (result.case_id and result.case_id not in CASES):
            return fallback
        if fallback.ambiguous_case:
            result.case_id = None
            result.ambiguous_case = True
        elif fallback.case_id:
            result.case_id = fallback.case_id
        if fallback.model:
            result.model = fallback.model
        if fallback.action == "forecast":
            result.action = "forecast"
            result.topic = fallback.topic
            result.minutes = fallback.minutes or result.minutes
            if not fallback.case_id and not re.search(r"knmi|cikm|nju|样本|个例|事件|编号", text, re.IGNORECASE):
                result.case_id = None
        if result.action == "forecast" and result.minutes is not None and "帧" not in text:
            result.lead = None
        return result

    def select(self, facts, question):
        selection = self._call(
            "select_evidence", EvidenceSelection, ASSESS, {"facts": facts, "question": question},
        )
        if selection is None:
            return None
        if len(set(selection.evidence_ids)) != len(selection.evidence_ids):
            return None
        if not selection.evidence_ids or any(key not in facts for key in selection.evidence_ids):
            return None
        return selection

    def business_intent(self, text):
        result = self._call("business_lookup", BusinessIntent,
            "仅识别已存业务记录的只读查询。区分风险事件、历史预报任务、雷达资料完整性、路网清单、"
            "模型可用状态和跨任务业务交班。新起报、当前回波分析、推进、修改操作都选其他。",
            {"question":text})
        return result.tool if result else "其他"

    def plan_duty(self, text, state):
        plan = self._call("plan_duty", DutyPlan,
            "交通防汛模拟值班。识别调整复核名额或时段(rank)、追问某区或清单名次(inspect)、"
            "反射率或回波强度峰值(intensity)、覆盖峰值(peak)、首末趋势(trend)、同目标修订(revision)、已到实况核查(verify)、交班草稿(draft)。只提取明确参数，其他请求用 other。禁止推进观测或修改记录。",
            {"message": text, "current": {k: state[k] for k in ("minutes", "k", "selected")}})
        if not plan or plan.operation == "other":
            return None
        zone = plan.zone
        if plan.position:
            if plan.position > len(state["selected"]):
                return {"error": "该名次没有入选对象。请指定一个网格。"}
            zone = state["selected"][plan.position - 1]
        return {"analysis": plan.operation, "k": plan.limit or state["k"], "minutes": plan.minutes or state["minutes"],
                "focus": zone, "draft": plan.operation == "draft", "mark": None,
                "note": "", "target": None, "confirm": False}

    def interpret_weather(self, text, pending=None):
        fallback = local_weather_intent(text, pending)
        if fallback.choice or (pending and not fallback.action and (fallback.location or fallback.duration)):
            return fallback
        instruction = (
            "仅提取真实天气任务的参数。hourly 查询指定地点的逐小时天气，day_offset 是用户明确指定的日期偏移。"
            "metric 根据提问选择 hot、cold、wind 或 rain，综合天气问题时留空。"
            "rain 查询近两小时的降水，minutes 是查询时长。compare 比较两个等长户外窗口，duration 是活动时长。"
            "用户明确说现在和等一会时，delays 是两个从当前起算的分钟偏移。clocks 是两处明确给出的 HH:MM。"
            "只填用户明确给出的地点、时长、日期或时间，禁止猜测地点、候选时间和活动时长。"
            "问什么时候出发且没有候选时只填 compare，候选由系统计算。补充条件时只返回新条件。"
        )
        parsed = self._call(
            "interpret_weather_request", WeatherIntent, instruction, {"message": text, "pending": pending},
            system=WEATHER_SYSTEM,
        )
        if parsed is None:
            return fallback
        supplied = fallback.model_dump(exclude_none=True)
        return WeatherIntent.model_validate({**parsed.model_dump(exclude_none=True), **supplied})
