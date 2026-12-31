from dataclasses import dataclass
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    state_dir: Path
    ssh_host: str | None
    worker_path: str | None
    api_key: str
    api_base: str | None
    api_model: str
    threshold_dbz: float = 40.0
    area_fraction: float = 0.01
    duration: int = 2
    qweather_host: str = ""
    qweather_key: str = ""
    ops_url: str = ""

    @classmethod
    def from_env(cls):
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
        return cls(
            ops_url=os.getenv("NOWCAST_OPS_URL",""),
            state_dir=Path(os.getenv("NOWCAST_STATE_DIR", ".state")),
            ssh_host=os.getenv("NOWCAST_SSH_HOST") or None,
            worker_path=os.getenv("NOWCAST_WORKER_PATH") or None,
            api_key=os.getenv("NOWCAST_LLM_API_KEY") or os.getenv("OPENAI_API_KEY", ""),
            api_base=os.getenv("NOWCAST_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL"),
            api_model=os.getenv("NOWCAST_LLM_MODEL", ""),
            threshold_dbz=float(os.getenv("NOWCAST_DBZ_THRESHOLD", "40")),
            area_fraction=float(os.getenv("NOWCAST_AREA_FRACTION", "0.01")),
            duration=int(os.getenv("NOWCAST_RISK_FRAMES", "2")),
            qweather_host=os.getenv("NOWCAST_QWEATHER_HOST", "").strip(),
            qweather_key=os.getenv("NOWCAST_QWEATHER_API_KEY", "").strip(),
        )

    def __post_init__(self):
        if self.ssh_host and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9_.-]*", self.ssh_host):
            raise ValueError("NOWCAST_SSH_HOST 应为 user@host")
        if self.worker_path and not re.fullmatch(r"/[a-zA-Z0-9_./-]+\.py", self.worker_path):
            raise ValueError("NOWCAST_WORKER_PATH 应为 Linux 绝对 Python 文件路径")
        if not (0 < self.threshold_dbz <= 80 and 0 < self.area_fraction <= 1 and 1 <= self.duration <= 10):
            raise ValueError("风险规则参数超出范围")

    @property
    def llm_configured(self):
        return bool(self.api_key and self.api_model)

    @property
    def weather_url(self):
        value = self.qweather_host.rstrip("/")
        if not value:
            return None
        try:
            parsed = urlsplit(value if "://" in value else f"https://{value}")
        except ValueError:
            return None
        if (
            parsed.scheme == "https" and not parsed.path and not parsed.query and not parsed.fragment
            and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+qweatherapi\.com", parsed.netloc, re.IGNORECASE | re.ASCII)
        ):
            return f"https://{parsed.netloc}"
        return None

    @property
    def rule_version(self):
        return f"replay-v1:dbz={self.threshold_dbz:g}:area={self.area_fraction:g}:frames={self.duration}:knmi=p95"
