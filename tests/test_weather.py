from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from tests import login_operator
import httpx

from backend.main import create_app
from backend.settings import Settings
from backend.weather import (
    Place, QWeather, RainPoint, WeatherService, clock_starts, minute_evidence, window_report,
)
from backend.weather_intent import WeatherIntent, local_weather_intent


TZ = ZoneInfo("Asia/Shanghai")
NANJING = {"id": "nanjing", "name": "南京", "lat": "32.04", "lon": "118.80",
           "adm1": "江苏", "adm2": "南京", "tz": "Asia/Shanghai"}


class WeatherTests(unittest.TestCase):
    def test_parse_time_and_outing(self):
        query = local_weather_intent("南京，户外活动 20 分钟，现在出发还是等 30 分钟？")
        self.assertEqual((query.action, query.location, query.duration, query.delays),
                         ("compare", "南京", 20, [0, 30]))
        query = local_weather_intent("南京明天几点最热")
        self.assertEqual((query.action, query.location, query.day_offset), ("hourly", "南京", 1))
        self.assertEqual(query.metric, "hot")
        self.assertEqual(local_weather_intent("明天南京有雨吗").metric, "rain")
        query = local_weather_intent("未来一小时会下雨吗")
        self.assertEqual((query.action, query.location, query.minutes), ("rain", None, 60))
        self.assertEqual(local_weather_intent("20 分钟", {"action": "compare"}).duration, 20)

    def test_window_boundaries_ties_and_missing_data(self):
        now = datetime(2026, 11, 29, 23, 50, tzinfo=TZ)
        starts = clock_starts(now, ["23:55", "00:05"])
        self.assertEqual(starts[1].day, 30)
        sample = {start: RainPoint(at=start, mm=0, kind="rain") for start in starts}
        window, _ = window_report(sample, starts[0], starts[0] + timedelta(minutes=10))
        self.assertEqual((window["expected"], window["available"], window["complete"]), (2, 1, False))

        class Provider:
            minutely = staticmethod(lambda place: (list(sample.values()), now.isoformat(), "", []))

        place = Place(id="nanjing", name="南京", label="南京", latitude=32.04, longitude=118.8, tz="Asia/Shanghai")
        data = minute_evidence(Provider(), place, WeatherIntent(action="compare", duration=5, clocks=["23:55","00:05"]), now)
        self.assertIn("并列", data["headline"])
        self.assertTrue(all(row["preferred"] for row in data["windows"]))
        data = minute_evidence(Provider(), place, WeatherIntent(action="compare", duration=10, clocks=["23:55","00:05"]), now)
        self.assertIn("资料不齐", data["headline"])
        self.assertFalse(any(row["preferred"] for row in data["windows"]))

    def wait_turn(self, client, conversation, text):
        turn = uuid4().hex
        url = f"/api/conversations/{conversation}"
        response = client.post(f"{url}/messages", json={"client_message_id": turn, "text": text})
        self.assertEqual(response.status_code, 202, response.text)
        until = monotonic() + 10
        while monotonic() < until:
            for event in client.get(f"{url}/events").json()["events"]:
                if event["turn_id"] == turn and event["kind"] == "assistant":
                    return event
            sleep(0.06)
        self.fail(f"no reply for {text}")

    def test_live_weather_flow_through_http_and_tools(self):
        now = datetime.now(timezone.utc).astimezone(TZ)
        grid = now.replace(minute=(now.minute // 5) * 5, second=0, microsecond=0)
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        calls = []

        def respond(req):
            calls.append(req.url.path)
            self.assertEqual(req.headers["X-QW-Api-Key"], "mock-key")
            if req.url.path == "/geo/v2/city/lookup":
                self.assertEqual(req.url.params["range"], "cn")
                if req.url.params["location"] == "鼓楼区":
                    first = {**NANJING, "id": "first", "name": "鼓楼区"}
                    second = {**first, "id": "second", "adm1": "福建", "adm2": "福州"}
                    return httpx.Response(200, json={"code": "200", "location": [first, second]})
                self.assertEqual(req.url.params["location"], "南京")
                return httpx.Response(200, json={"code": "200", "location": [NANJING]})
            if req.url.path == "/v7/minutely/5m":
                self.assertEqual(req.url.params["location"], "118.80,32.04")
                return httpx.Response(200, json={
                    "code": "200", "updateTime": grid.isoformat(), "fxLink": "https://www.qweather.com/",
                    "refer": {"sources": ["fixture attribution"]},
                    "minutely": [{"fxTime": (grid + timedelta(minutes=5 * i)).isoformat(),
                                  "precip": "0.2" if i < 5 else "0", "type": "rain"} for i in range(24)],
                })
            self.assertEqual(req.url.path, "/weather/v1/hourly/32.04/118.80")
            return httpx.Response(200, json={
                "metadata": {"attributions": ["fixture attribution"]},
                "hours": [{
                    "forecastTime": (tomorrow + timedelta(hours=hour)).isoformat(),
                    "condition": {"text": "多云"}, "temperature": {"value": degrees, "unit": "°C"},
                    "wind": {"speed": {"value": 1.2, "unit": "m/s"}},
                    "precipitation": {"amount": {"value": 0, "unit": "mm"}, "probability": 0.15},
                } for hour, degrees in ((11, 15), (14, 18), (15, 17))],
            })

        with TemporaryDirectory() as directory, httpx.Client(
            base_url="https://mock.qweatherapi.com", transport=httpx.MockTransport(respond),
            headers={"X-QW-Api-Key": "mock-key"},
        ) as upstream:
            settings = Settings(Path(directory), None, None, "", None, "")
            service = WeatherService(QWeather(upstream))
            with TestClient(create_app(settings, weather=service)) as client:
                login_operator(client)
                self.assertTrue(client.get("/api/health").json()["weather_configured"])
                live = client.post("/api/conversations", json={"mode": "live"}).json()["conversation_id"]
                self.assertIn("哪个城市", self.wait_turn(client, live, "未来一小时会下雨吗")["text"])
                self.assertEqual(calls, [])
                answer = self.wait_turn(client, live, "南京")["weather"]
                self.assertEqual(answer["kind"], "rain")
                self.assertEqual(answer["windows"][0]["expected"], 12)
                self.assertEqual(answer["attributions"], ["fixture attribution"])
                self.assertIn("多少分钟", self.wait_turn(client, live, "现在出发还是等 30 分钟")["text"])
                answer = self.wait_turn(client, live, "20 分钟")["weather"]
                self.assertEqual(answer["kind"], "compare")
                self.assertEqual(len(answer["windows"]), 2)
                self.assertTrue(answer["windows"][1]["preferred"])
                self.assertFalse(answer["windows"][0]["preferred"])
                answer = self.wait_turn(client, live, "明天几点最热")["weather"]
                self.assertIn("18 °C", answer["headline"])
                self.assertIn("14:00", answer["headline"])
                self.assertIn("多个地点", self.wait_turn(client, live, "鼓楼区未来一小时会下雨吗")["text"])
                self.assertIn("福州", self.wait_turn(client, live, "2")["weather"]["location"])
                replay = client.post("/api/conversations").json()["conversation_id"]
                self.assertIn("CIKM-001", self.wait_turn(client, replay, "有哪些可用个例？")["text"])

    def test_weather_configuration_and_unavailable_response(self):
        with TemporaryDirectory() as directory:
            settings = Settings(Path(directory), None, None, "", None, "")
            with TestClient(create_app(settings)) as client:
                login_operator(client)
                live = client.post("/api/conversations", json={"mode": "live"}).json()["conversation_id"]
                self.assertFalse(client.get("/api/health").json()["weather_configured"])
                self.assertIn("暂未配置", self.wait_turn(client, live, "南京未来一小时会下雨吗")["text"])
        with httpx.Client(base_url="https://mock.qweatherapi.com",
                          transport=httpx.MockTransport(lambda req: httpx.Response(503))) as upstream:
            service = WeatherService(QWeather(upstream))
            text, _, data = service.respond(WeatherIntent(action="rain", location="南京"), {}, datetime.now(timezone.utc))
            self.assertIn("暂时无法提供预报", text)
            self.assertIsNone(data)

    def test_weather_host_accepts_console_assigned_subdomains(self):
        for hostname in ("mock.qweatherapi.com", "https://example.xy.qweatherapi.com/"):
            with self.subTest(hostname=hostname):
                settings = Settings(Path("unused"), None, None, "", None, "", qweather_host=hostname)
                expected = hostname if hostname.startswith("https://") else f"https://{hostname}"
                self.assertEqual(settings.weather_url, expected.rstrip("/"))

        for hostname in (
            "qweatherapi.com", "http://example.xy.qweatherapi.com", "example.xy.qweatherapi.com/path",
            "example.xy.qweatherapi.com.evil.example", "example.xy.qweatherapi.com@evil.example",
            "example..qweatherapi.com", "example.xy.qweatherapi.com:8443",
        ):
            with self.subTest(hostname=hostname):
                settings = Settings(Path("unused"), None, None, "", None, "", qweather_host=hostname)
                self.assertIsNone(settings.weather_url)


if __name__ == "__main__":
    unittest.main()
