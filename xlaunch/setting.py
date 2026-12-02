"""加载 Harness 模型配置和 OpenSandbox 连接参数。"""

import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict


class ModelConfig(BaseModel):
    """harness.toml 中 [model] 表的结构。"""

    model_config = ConfigDict(extra="forbid")

    id: str = ""
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"


@dataclass(frozen=True)
class Settings:
    image: str
    sandbox_domain: str
    sandbox_protocol: str
    # 包含模型密钥，避免在打印 Settings 时带出。
    model_env: dict[str, str] = field(repr=False)


class SettingsError(ValueError):
    """配置缺失或无效，当前请求无法启动 Harness。"""


SETTINGS_TTL_SECONDS = 30
_settings_lock = Lock()
_settings_cache: tuple[float, Settings] | None = None


def get_settings() -> Settings:
    """为 FastAPI 提供配置，读取失败时在打开 SSE 流前返回 HTTP 503。"""
    try:
        return load_settings()
    except SettingsError as exc:
        raise HTTPException(503, str(exc)) from exc


def load_settings() -> Settings:
    """返回配置快照，并在缓存过期后的首次调用时重新加载。"""
    global _settings_cache

    # FastAPI 可能在多个线程中加载配置，过期时只允许一个线程刷新。
    with _settings_lock:
        if _settings_cache is None or monotonic() >= _settings_cache[0]:
            _settings_cache = None
            settings = _read_settings()
            _settings_cache = (monotonic() + SETTINGS_TTL_SECONDS, settings)
        else:
            _, settings = _settings_cache

    # Settings 中的字典仍可变，返回副本以隔离不同请求。
    return replace(settings, model_env=settings.model_env.copy())


def _read_settings() -> Settings:
    try:
        with Path("harness.toml").open("rb") as config_file:
            config = ModelConfig.model_validate(
                tomllib.load(config_file).get("model", {})
            )
    except FileNotFoundError as exc:
        raise SettingsError("Create harness.toml in the working directory.") from exc
    except (OSError, ValueError) as exc:
        raise SettingsError("Check the [model] configuration in harness.toml.") from exc

    # TOML 保存模型参数和密钥变量名，密钥值由服务端环境提供。
    model = config.id.strip()
    api_key = os.getenv(config.api_key_env.strip(), "").strip()
    base_url = config.base_url.strip()
    if not model or not api_key:
        raise SettingsError(
            "Configure the model ID and its API key environment variable."
        )

    try:
        url = urlsplit(base_url)
        host = url.hostname
        _ = url.port
    except ValueError as exc:
        raise SettingsError("Configure a valid model base URL.") from exc
    if not host or url.scheme not in {"https", "http"} or url.username or url.password:
        raise SettingsError("Configure a valid model base URL.")

    return Settings(
        image=os.getenv("XLAUNCH_SANDBOX_IMAGE", "xlaunch-worker:local"),
        sandbox_domain=os.getenv("OPEN_SANDBOX_DOMAIN", "127.0.0.1:8090"),
        sandbox_protocol=os.getenv("OPEN_SANDBOX_PROTOCOL", "http"),
        # Worker 通过命令环境读取模型参数，宿主机配置文件留在服务端。
        model_env={
            "OPENAI_MODEL": model,
            "OPENAI_API_KEY": api_key,
            "OPENAI_BASE_URL": base_url,
        },
    )
