import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field


class WeatherIntent(BaseModel):
    action: Literal["hourly", "rain", "compare"] | None = None
    location: str | None = Field(default=None, min_length=2, max_length=50)
    day_offset: int | None = Field(default=None, ge=0, le=6)
    hour: int | None = Field(default=None, ge=0, le=23)
    metric: Literal["hot", "cold", "wind", "rain"] | None = None
    minutes: int | None = Field(default=None, ge=1, le=120, description="分钟降水查询时长")
    duration: int | None = Field(default=None, ge=1, le=120, description="每个户外活动窗口的时长")
    delays: list[Annotated[int, Field(ge=0, le=120)]] | None = Field(default=None, min_length=2, max_length=2)
    clocks: list[Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]] | None = Field(default=None, min_length=2, max_length=2)
    choice: int | None = Field(default=None, ge=1, le=5)


PERIOD = r"(?:[0-9一二两三四五六七八九十]+\s*(?:个\s*)?(?:分钟|小时)|半(?:个)?小时)"
CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
LOCATION = re.compile(r"^[\u4e00-\u9fff]{2,18}$")
BOUNDARY = re.compile(r"今天|明天|后天|\d天后|未来|接下来|现在|户外|活动|骑车|步行|出行|出发|天气|会不会|下雨|有雨|降雨|降水|几点|[,，。?？\s]")


def local_weather_intent(message, pending=None):
    from .llm import requested_minutes

    text = message.strip()
    bare = text.strip(" 。？?！!")
    found = re.match(r"^(?:选|第)?\s*([1-5])\s*(?:个|号)?$", bare)
    if found:
        return WeatherIntent(choice=int(found[1]))

    parts = re.sub(r"^(?:请问|帮我查(?:一下)?|查一下|看看|我在|我从|今天|明天|后天|在)+", "", bare)
    place = BOUNDARY.split(parts.lstrip(), maxsplit=1)[0].removesuffix("的").removesuffix("会")
    if not LOCATION.fullmatch(place) or re.search(r"多少|多久|哪里|这里|时候|还是|要不要|有没有|出门|等|下班|会下|下雨|怎么", place):
        place = None
    if place == bare and re.search(r"小时|分钟|时长|大概|点|最热|最冷", bare):
        place = None

    clocks = [f"{int(hour):02d}:{minute}" for hour, minute in CLOCK.findall(text)]
    wait = re.search(r"(?:等|推迟)\s*(" + PERIOD + ")", text)
    duration_text = re.search(r"(?:户外|活动|骑车|步行|出行|路程|用时|耗时|时长|需要|要走)[^，。？！?\d]{0,5}(" + PERIOD + ")", text)
    if not duration_text:
        duration_text = re.fullmatch(r"(?:大概|大约|约|要)?\s*(" + PERIOD + ")", bare)
    duration = requested_minutes(duration_text[1]) if duration_text else None
    duration = duration if duration and duration <= 120 else None
    delay = requested_minutes(wait[1]) if wait else None

    if len(clocks) == 2 or wait or re.search(r"对比.*出发|什么时候出发|何时出发|哪个时间|选.*时间|什么时候出门|适合出发", text):
        return WeatherIntent(
            action="compare", location=place, duration=duration,
            clocks=clocks if len(clocks) == 2 else None,
            delays=[0, delay] if delay and delay <= 120 and "现在" in text else None,
        )
    if duration and pending and pending.get("action") == "compare":
        return WeatherIntent(duration=duration, location=place)
    minute_limit = requested_minutes(text)
    rain = re.search(r"雨|降水|雪", text)
    soon = re.search(r"未来|接下来|现在|过会|待会|一会|多久|会不会|什么时候", text)
    day = 2 if "后天" in text else 1 if "明天" in text else 0 if "今天" in text or "今晚" in text else None
    relative_day = re.search(r"(?<!\d)([0-6])\s*天后", text)
    if relative_day:
        day = int(relative_day[1])
    if rain and day is None and (soon or minute_limit):
        return WeatherIntent(action="rain", location=place, minutes=min(minute_limit or 60, 120))
    if day is not None or re.search(r"天气|气温|温度|最热|最冷|风力|风速|阵风|降水|下雨|有雨", text):
        exact_hour = re.search(r"(?<!\d)([01]?\d|2[0-3])\s*点", text.replace("几点", ""))
        hour = int(exact_hour[1]) if exact_hour else int(clocks[0][:2]) if clocks else None
        if hour is not None and hour < 12 and re.search(r"下午|晚上|傍晚", text):
            hour += 12
        metric = ("cold" if re.search(r"最冷|最凉|最低", text) else "hot" if re.search(r"最热|最高", text) else
                  "wind" if re.search(r"风力|风速|阵风|大风", text) else "rain" if rain else None)
        return WeatherIntent(action="hourly", location=place, day_offset=day, hour=hour, metric=metric)
    return WeatherIntent(location=place)
