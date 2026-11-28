import json
import logging
import re
from typing import Literal
from urllib.parse import urlsplit

from openai import OpenAI, OpenAIError
from pydantic import BaseModel, Field, ValidationError

from worker.registry import CASES, MODELS

from .prompts import ASSESS, INTENT, SYSTEM


log = logging.getLogger(__name__)


class Intent(BaseModel):
    action: Literal["list_cases", "begin", "advance", "status", "result", "observation", "help"]
    case_id: str | None = None
    model: Literal["forecast_knmi_dbz", "forecast_njucpol_dualpol"] | None = None
    lead: int | None = Field(default=None, ge=1, le=12)
    observation_frame: int | None = Field(default=None, ge=1, le=20)


class EvidenceSelection(BaseModel):
    evidence_ids: list[str] = Field(max_length=4)
    review: Literal["next_frame", "affected_grid", "aligned_forecast"]


def case_candidates(text):
    candidates = set()
    for case_id, case in CASES.items():
        if case_id.lower() in text or case["source"].lower() in text:
            candidates.add(case_id)
        if case["domain"] == "KNMI":
            index = int(case_id.split("-")[1])
            alias = (str(index), "一二三"[index - 1])
            if re.search(r"knmi\s*(?:的)?\s*第?\s*(?:" + "|".join(alias) + r")\s*(?:号|个|$)", text):
                candidates.add(case_id)
        elif re.search(r"(?<!\d)" + case_id.split("-")[1] + r"\s*号?\s*事件", text):
            candidates.add(case_id)
    return candidates


def local_intent(message):
    text = message.lower()
    candidates = case_candidates(text)
    case_id = next(iter(candidates)) if len(candidates) == 1 else None
    model = None
    if re.search(r"双偏振|三变量|多变量|work2|forecast_njucpol_dualpol", text):
        model = "forecast_njucpol_dualpol"
    if re.search(r"单变量|diffcast|forecast_knmi_dbz|只用\s*dbz", text):
        model = "forecast_knmi_dbz" if model is None else None
    frame_match = re.search(r"(第|\+)\s*(\d{1,2})\s*帧", text)
    frame = int(frame_match[2]) if frame_match else None
    lead = frame if frame and frame <= 12 else None
    observation_frame = None
    if re.search(r"(?:可用|列出|有哪些|查看|列举).*个例|个例列表", text):
        action = "list_cases"
    elif re.search(r"任务.*(?:进度|状态)|跑完了|还要多久", text):
        action = "status"
    elif re.search(r"(?:推进|前进|下一|再来)(?:到)?\s*(?:一|1)?\s*帧", text):
        action = "advance"
    elif re.search(r"实况|最新观测|回看观测", text):
        action = "observation"
        if frame_match and frame_match[1] == "第":
            observation_frame = frame if 1 <= frame <= 20 else None
            lead = None
    elif lead or re.search(r"为什么|风险变化|研判|上次|总结|复核|预测结果", text):
        action = "result"
    elif re.search(r"怎么|如何|区别|为什么|支持|介绍|是什么", text):
        action = "help"
    elif case_id or re.search(r"回放|起报|外推|开始监测|^开始", text):
        action = "begin"
    else:
        action = "help"
    return Intent(action=action, case_id=case_id, model=model, lead=lead, observation_frame=observation_frame)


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

    def _call(self, name, contract, instruction, payload):
        if self.client is None:
            return None
        tool = {"name": name, "description": instruction, "parameters": contract.model_json_schema()}
        try:
            decision = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": f"{SYSTEM}\n{instruction}"},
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
        if fallback.action == "observation":
            return fallback
        result = self._call("interpret_request", Intent, INTENT, {
            "message": text, "latest": current,
            "cases": list(CASES), "models": {key: model["description"] for key, model in MODELS.items()},
        })
        if result is None or (result.case_id and result.case_id not in CASES):
            return fallback
        if len(case_candidates(text.lower())) > 1:
            result.case_id = None
        elif fallback.case_id:
            result.case_id = fallback.case_id
        if fallback.model:
            result.model = fallback.model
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
