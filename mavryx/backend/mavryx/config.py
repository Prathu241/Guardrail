"""Configuration from the environment (or a local .env file that is never committed)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv() -> None:
    for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if candidate.is_file():
            for line in candidate.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return


@dataclass(frozen=True)
class Settings:
    agnes_api_key: str | None
    agnes_base_url: str
    agnes_model: str
    agnes_timeout_s: float
    agnes_max_retries: int
    agnes_json_mode: bool
    agnes_price_in_per_mtok: float | None
    agnes_price_out_per_mtok: float | None
    db_path: str
    solver_seconds: float


def _float(name: str) -> float | None:
    v = os.environ.get(name)
    return float(v) if v not in (None, "") else None


def load() -> Settings:
    _load_dotenv()
    return Settings(
        agnes_api_key=os.environ.get("AGNES_API_KEY") or None,
        agnes_base_url=os.environ.get("AGNES_BASE_URL", "https://apihub.agnes-ai.com/v1").rstrip("/"),
        agnes_model=os.environ.get("AGNES_MODEL", "agnes-2.5-flash"),
        agnes_timeout_s=float(os.environ.get("AGNES_TIMEOUT_S", "45")),
        agnes_max_retries=int(os.environ.get("AGNES_MAX_RETRIES", "3")),
        agnes_json_mode=os.environ.get("AGNES_JSON_MODE", "1").lower() not in ("0", "false", "no"),
        agnes_price_in_per_mtok=_float("AGNES_PRICE_IN_PER_MTOK"),
        agnes_price_out_per_mtok=_float("AGNES_PRICE_OUT_PER_MTOK"),
        db_path=os.environ.get("MAVRYX_DB", "mavryx.db"),
        solver_seconds=float(os.environ.get("MAVRYX_SOLVER_SECONDS", "5")),
    )
