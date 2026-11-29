from datetime import datetime, timedelta, timezone
from fractions import Fraction
from math import ceil
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from .weather_intent import WeatherIntent


STEP = timedelta(minutes=5)
SOURCE = "https://www.qweather.com/"


class WeatherUnavailable(Exception):
    pass


class Place(BaseModel):
    id: str
    name: str
    label: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    tz: str


class RainPoint(BaseModel):
    at: AwareDatetime
    mm: float = Field(ge=0, allow_inf_nan=False)
    kind: str


class HourPoint(BaseModel):
    at: AwareDatetime
    condition: str
    temperature: float = Field(allow_inf_nan=False)
    wind: float = Field(ge=0, allow_inf_nan=False)
    mm: float = Field(ge=0, allow_inf_nan=False)
    probability: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)


def source_url(value):
    return value if isinstance(value, str) and re.fullmatch(r"https://(?:[a-z0-9-]+\.)*qweather\.com(?:/[^\s]*)?", value) else SOURCE


def rows(payload, key):
    data = payload.get(key)
    if not isinstance(data, list) or not data:
        raise WeatherUnavailable("所选地点和时段暂无可用的天气预报。")
    return data


class QWeather:
    def __init__(self, client):
        self.client = client

    def request(self, path, **params):
        try:
            response = self.client.get(path, params=params)
            if response.status_code == 204:
                raise WeatherUnavailable("所选地点和时段暂无可用的天气预报。")
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise WeatherUnavailable("所选地点和时段暂无可用的天气预报。") from error
            raise WeatherUnavailable("天气接口暂时无法提供预报，请稍后重试。") from error
        except (httpx.HTTPError, ValueError) as error:
            raise WeatherUnavailable("天气接口暂时无法提供预报，请稍后重试。") from error
        if not isinstance(payload, dict):
            raise WeatherUnavailable("天气接口返回的数据无法核验。")
        if str(payload.get("code", 200)) in {"204", "404"}:
            raise WeatherUnavailable("所选地点和时段暂无可用的天气预报。")
        if str(payload.get("code", 200)) != "200":
            raise WeatherUnavailable("天气接口暂时无法提供预报，请稍后重试。")
        return payload

    def places(self, query):
        district = re.fullmatch(r"(.+?市)(.+[区县])", query)
        name = district[2] if district else query
        params = {"location": name, "range": "cn", "number": 10, "lang": "zh"}
        if district:
            params["adm"] = district[1]
        payload = self.request("/geo/v2/city/lookup", **params)
        locations = {}
        for row in rows(payload, "location"):
            label = " · ".join(dict.fromkeys(row[key] for key in ("adm1", "adm2", "name") if row.get(key)))
            place = Place(id=row["id"], name=row["name"], label=label, latitude=row["lat"],
                          longitude=row["lon"], tz=row["tz"])
            locations[place.id] = place
        exact = [place for place in locations.values()
                 if place.name.removesuffix("市") == name.removesuffix("市")]
        return (exact or list(locations.values()))[:5]

    def hourly(self, place, hours):
        payload = self.request(f"/weather/v1/hourly/{place.latitude:.2f}/{place.longitude:.2f}",
                               hours=hours, localTime="true", lang="zh-hans")
        points = []
        for row in rows(payload, "hours"):
            if row["temperature"]["unit"] != "°C" or row["wind"]["speed"]["unit"] != "m/s" or row["precipitation"]["amount"]["unit"] != "mm":
                raise WeatherUnavailable("逐小时天气的计量单位无法核验。")
            points.append(HourPoint(
                at=row["forecastTime"], condition=row["condition"]["text"],
                temperature=row["temperature"]["value"], wind=row["wind"]["speed"]["value"],
                mm=row["precipitation"]["amount"]["value"],
                probability=row["precipitation"].get("probability"),
            ))
        return points, payload.get("metadata", {}).get("attributions") or []

    def minutely(self, place):
        payload = self.request("/v7/minutely/5m", location=f"{place.longitude:.2f},{place.latitude:.2f}", lang="zh")
        points = [RainPoint(at=row["fxTime"], mm=row["precip"], kind=row["type"])
                  for row in rows(payload, "minutely")]
        return points, payload.get("updateTime"), source_url(payload.get("fxLink")), payload.get("refer", {}).get("sources") or []


def window_report(points, start, end):
    """Compare the provider's timestamped samples in a half-open activity window."""
    origin = min(points)
    first = ceil((start - origin) / STEP)
    last = ceil((end - origin) / STEP)
    expected = [origin + i * STEP for i in range(first, last)]
    samples = [points[stamp] for stamp in expected if stamp in points]
    wet = sum(point.mm > 0 for point in samples)
    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "expected": len(expected), "available": len(samples), "wet": wet,
        "max_mm": max((point.mm for point in samples), default=None),
        "complete": bool(expected) and len(expected) == len(samples),
    }, samples


def rank(window):
    return Fraction(window["wet"], window["available"]), window["max_mm"]


def clock_starts(now, clocks):
    starts = []
    for clock in clocks:
        hours, minutes = map(int, clock.split(":"))
        local = now.replace(hour=hours, minute=minutes, second=0, microsecond=0)
        starts.append(local if local >= now else local + timedelta(days=1))
    return starts


def minute_evidence(provider, place, query, now):
    samples, updated_at, link, sources = provider.minutely(place)
    points = {point.at.astimezone(now.tzinfo): point for point in samples}
    if query.action == "rain":
        duration = query.minutes or 60
        window, samples = window_report(points, now, now + timedelta(minutes=duration))
        wet = [point for point in samples if point.mm > 0]
        if wet:
            headline = (f"已取得的时点中，降水出现在 {wet[0].at.astimezone(now.tzinfo):%H:%M} 至 "
                        f"{wet[-1].at.astimezone(now.tzinfo):%H:%M} 之间，共 {len(wet)} 个时点。")
        elif window["available"]:
            headline = "已有预报时点的降水量均为 0。"
        else:
            headline = "该时段没有可用的 5 分钟预报时点。"
        if not window["complete"]:
            headline += "请求时段资料不齐，结论仅覆盖已有时点。"
        windows, ranked = [window], []
    else:
        duration = query.duration
        explicit = bool(query.clocks or query.delays)
        if query.clocks:
            starts = clock_starts(now, query.clocks)
        elif query.delays:
            starts = [now + timedelta(minutes=delay) for delay in query.delays]
        else:
            starts = [now + i * STEP for i in range((60 - duration) // 5 + 1)]
        if explicit and len(set(starts)) != len(starts):
            raise WeatherUnavailable("请提供两个不同的出发时刻。")
        candidates = [window_report(points, start, start + timedelta(minutes=duration)) for start in starts]
        complete = [i for i, (window, _) in enumerate(candidates) if window["complete"]]
        if (explicit and len(complete) != len(candidates)) or not complete:
            headline = "候选时段的分钟预报资料不齐，暂时无法比较出发窗口。"
            ranked = []
        else:
            best = min(rank(candidates[i][0]) for i in complete)
            ranked = [i for i in complete if rank(candidates[i][0]) == best]
            if len(complete) == 1:
                headline = "目前只有一个候选窗口有完整预报。"
            elif len(ranked) == 1:
                start = datetime.fromisoformat(candidates[ranked[0]][0]["start"])
                headline = f"按这个地点的降水预报，优先考虑 {start:%m-%d %H:%M} 出发。"
            else:
                headline = f"{len(ranked)} 个候选窗口的降水指标并列，可按自己的时间安排选择。"
        indices = (list(range(len(candidates))) if explicit else
                   sorted(complete, key=lambda i: (rank(candidates[i][0]), i))[:3])
        windows = [{**candidates[i][0], "preferred": i in ranked} for i in indices]
        samples = sorted({point.at: point for i in indices for point in candidates[i][1]}.values(), key=lambda point: point.at)
        if not explicit and complete:
            headline += f"共比较 {len(complete)} 个资料完整的窗口，下面列出最多 3 个优先选项。"
    return {
        "kind": query.action, "headline": headline, "windows": windows,
        "points": [{**point.model_dump(mode="json"), "at": point.at.astimezone(now.tzinfo).isoformat()} for point in samples],
        "updated_at": updated_at, "source_url": link, "attributions": sources,
    }


def hourly_evidence(provider, place, query, now):
    offset = query.day_offset or 0
    target = now.date() + timedelta(days=offset)
    hours, sources = provider.hourly(place, (offset + 1) * 24)
    points = [point.model_copy(update={"at": point.at.astimezone(now.tzinfo)}) for point in hours]
    points = sorted((point for point in points if point.at.date() == target and
                    (query.hour is None or query.hour == point.at.hour)), key=lambda point: point.at)
    if not points:
        raise WeatherUnavailable("该日期或时段暂无可用的逐小时预报。")
    first, last = points[0], points[-1]
    period = f"{first.at:%m-%d} 已有的 {first.at:%H:%M} 至 {last.at:%H:%M} 预报中，"
    if query.hour is not None:
        headline = (f"{first.at:%m-%d %H:%M} 预计{first.condition}，气温 {first.temperature:g} °C，"
                    f"风速 {first.wind:g} m/s，小时降水量 {first.mm:g} mm。")
    elif query.metric == "rain":
        wet = [point for point in points if point.mm > 0]
        headline = period + (f"有 {len(wet)} 个时点预计有降水，最早为 {wet[0].at:%H:%M}。"
                             if wet else "已有时点的预报降水量均为 0。")
    elif query.metric == "wind":
        windiest = max(points, key=lambda point: point.wind)
        headline = period + f"最大预报风速 {windiest.wind:g} m/s，出现在 {windiest.at:%H:%M}。"
    elif query.metric in {"hot", "cold"}:
        feature = max if query.metric == "hot" else min
        point = feature(points, key=lambda point: point.temperature)
        label = "最高" if query.metric == "hot" else "最低"
        headline = period + f"{label}气温 {point.temperature:g} °C，出现在 {point.at:%H:%M}。"
    else:
        low = min(point.temperature for point in points)
        high = max(point.temperature for point in points)
        wet_hours = sum(point.mm > 0 for point in points)
        headline = period + f"气温 {low:g} 至 {high:g} °C，有 {wet_hours} 个时点预计有降水。"
    return {
        "kind": "hourly", "headline": headline, "windows": [], "points": [point.model_dump(mode="json") for point in points],
        "updated_at": None, "source_url": SOURCE, "attributions": sources,
    }


class WeatherService:
    def __init__(self, provider):
        self.provider = provider

    @property
    def configured(self):
        return self.provider is not None

    def respond(self, intent, context, submitted_at):
        pending = context.get("pending", {})
        if not pending.get("action") or intent.action is None or intent.action == pending.get("action"):
            supplied = intent.model_dump(exclude_none=True)
            if supplied.get("delays"):
                pending = {key: value for key, value in pending.items() if key != "clocks"}
            if supplied.get("clocks"):
                pending = {key: value for key, value in pending.items() if key != "delays"}
            intent = WeatherIntent.model_validate({**pending, **supplied})
        state = {**context, "pending": intent.model_dump(exclude_none=True, exclude={"choice"})}
        choices = context.get("choices", [])
        pick = intent.choice
        if pick:
            if not choices or pick > len(choices):
                return "请先说明要查的城市或区县，再选择相应地点。", state, None
            state["place"] = choices[pick - 1]
            state["query"] = intent.location
            state.pop("choices", None)
        elif intent.location and intent.location != context.get("query"):
            state.pop("place", None)
            state.pop("query", None)
            state.pop("choices", None)
        if intent.action is None:
            return "你想查这个地点的哪段天气？可以问“明天几点最热”或比较两个出发时间。", state, None
        if not (intent.location or state.get("place")):
            return "你要查哪个城市或区县？例如“南京”或“南京市鼓楼区”。", state, None
        if intent.action == "compare" and intent.duration is None:
            return "这段户外活动预计需要多少分钟？我会用相同的时长比较出发窗口。", state, None
        if intent.action == "compare" and intent.duration > 60 and not (intent.delays or intent.clocks):
            return "这段活动超过一小时，请给出两个候选出发时间，再比较完整活动时段。", state, None
        if not self.configured:
            return "真实天气暂未配置。需要在本机 .env 配置 NOWCAST_QWEATHER_HOST 和 NOWCAST_QWEATHER_API_KEY，再重启后端。", state, None
        try:
            place = Place.model_validate(state["place"]) if state.get("place") else None
            if place is None:
                locations = self.provider.places(intent.location)
                if len(locations) != 1:
                    state["choices"] = [loc.model_dump() for loc in locations]
                    labels = "\n".join(f"{i} · {loc.label}" for i, loc in enumerate(locations, 1))
                    return f"找到多个地点。请选择序号，或补充区县。\n\n{labels}", state, None
                place = locations[0]
                state.update(place=place.model_dump(), query=intent.location)
            now = submitted_at.astimezone(ZoneInfo(place.tz))
            data = hourly_evidence(self.provider, place, intent, now) if intent.action == "hourly" else minute_evidence(self.provider, place, intent, now)
        except WeatherUnavailable as error:
            return str(error), state, None
        except (KeyError, TypeError, ValueError, ValidationError, ZoneInfoNotFoundError):
            return "天气数据的时间或数值无法核验，请稍后重试。", state, None
        reply = f"{place.label} · {data['headline']}"
        data.update(location=place.label, timezone=place.tz, queried_at=datetime.now(timezone.utc).isoformat())
        state.pop("pending", None)
        return reply, state, data
