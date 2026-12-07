"""Environment-backed local Ollama configuration."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
from urllib.parse import urlsplit


def _float_setting(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError as error:
        raise ValueError(f"{name} must be a number.") from error
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite.")
    return value


def _int_setting(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as error:
        raise ValueError(f"{name} must be an integer.") from error
    return value


@dataclass(frozen=True)
class OllamaSettings:
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:4b"
    timeout: float = 120.0
    temperature: float = 0.2
    top_p: float = 0.9
    num_predict: int = 2048

    @classmethod
    def from_environment(cls) -> "OllamaSettings":
        settings = cls(
            base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip().rstrip("/"),
            model=os.getenv("OLLAMA_MODEL", "qwen3:4b").strip(),
            timeout=_float_setting("OLLAMA_TIMEOUT", 120.0),
            temperature=_float_setting("OLLAMA_TEMPERATURE", 0.2),
            top_p=_float_setting("OLLAMA_TOP_P", 0.9),
            num_predict=_int_setting("OLLAMA_NUM_PREDICT", 2048),
        )
        parsed_url = urlsplit(settings.base_url)
        if (
            parsed_url.scheme != "http"
            or parsed_url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise ValueError("OLLAMA_BASE_URL must be a local HTTP loopback URL.")
        if not settings.model or len(settings.model) > 128:
            raise ValueError("OLLAMA_MODEL must contain 1 to 128 characters.")
        if not 1.0 <= settings.timeout <= 600.0:
            raise ValueError("OLLAMA_TIMEOUT must be between 1 and 600 seconds.")
        if not 0.0 <= settings.temperature <= 2.0:
            raise ValueError("OLLAMA_TEMPERATURE must be between 0 and 2.")
        if not 0.0 < settings.top_p <= 1.0:
            raise ValueError("OLLAMA_TOP_P must be greater than 0 and at most 1.")
        if not 64 <= settings.num_predict <= 8192:
            raise ValueError("OLLAMA_NUM_PREDICT must be between 64 and 8192.")
        return settings
