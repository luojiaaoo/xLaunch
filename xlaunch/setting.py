"""加载 Harness 模型配置和 OpenSandbox 连接参数。"""

import os
from typing import Literal
from urllib.parse import urlsplit

from anyio import Path
from async_lru import alru_cache
from asyncer import asyncify
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

HARNESS_CONFIG_FILE = "harness.toml"
SETTINGS_TTL_SECONDS = 30


class SettingsError(RuntimeError):
    """配置缺失或无效，当前请求无法启动 Harness。"""


class ModelConfig(BaseModel):
    """harness.toml 中 [model] 表的结构。"""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    id: str = ""
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"
    _api_key: str = PrivateAttr()

    def model_post_init(self, context: object) -> None:
        # 密钥只在初始化时读取，保存在私有属性里，避免进入配置序列化。
        self._api_key = os.getenv(self.api_key_env, "").strip()
        if not self.id or not self._api_key:
            raise SettingsError(
                "Configure the model ID and its API key environment variable."
            )

        try:
            url = urlsplit(self.base_url)
            host = url.hostname
            _ = url.port
        except ValueError as exc:
            raise SettingsError("Configure a valid model base URL.") from exc
        if (
            not host
            or url.scheme not in {"https", "http"}
            or url.username
            or url.password
        ):
            raise SettingsError("Configure a valid model base URL.")

    def worker_env(self) -> dict[str, str]:
        """为每次沙箱执行构造独立的模型环境变量。"""
        return {
            "OPENAI_MODEL": self.id,
            "OPENAI_API_KEY": self._api_key,
            "OPENAI_BASE_URL": self.base_url,
        }


class SandboxConfig(BaseModel):
    """harness.toml 中 [sandbox] 表的结构。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    image: str = "xlaunch-worker:local"
    domain: str = "127.0.0.1:8090"
    protocol: Literal["http", "https"] = "http"


class Settings(BaseSettings):
    """与 harness.toml 的顶层表一一对应。"""

    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, toml_file=HARNESS_CONFIG_FILE
    )

    model: ModelConfig = Field(default_factory=ModelConfig)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # 配置项由 TOML 提供，密钥值按 api_key_env 从环境变量读取。
        return (TomlConfigSettingsSource(settings_cls),)


@alru_cache(maxsize=1, ttl=SETTINGS_TTL_SECONDS)
async def load_settings() -> Settings:
    """在线程中创建配置，并缓存成功加载的结果。"""
    try:
        await Path(HARNESS_CONFIG_FILE).stat()
        # Pydantic 的 TOML 加载器是同步的，在工作线程中调用它。
        return await asyncify(Settings)()
    except FileNotFoundError as exc:
        raise HTTPException(
            503, "Create harness.toml in the working directory."
        ) from exc
    except SettingsError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "Check the configuration in harness.toml.") from exc
