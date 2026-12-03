"""加载 Harness 模型配置、OpenSandbox 连接参数和本地存储路径。"""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from anyio import Path as AsyncPath
from async_lru import alru_cache
from asyncer import asyncify
from fastapi import HTTPException
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

HARNESS_CONFIG_FILE = Path(__file__).with_name("harness.toml")
SETTINGS_TTL_SECONDS = 30


class SettingsError(RuntimeError):
    """配置缺失或无效，当前请求无法启动 Harness。"""


class ModelConfig(BaseModel):
    """harness.toml 中 [model] 表的结构。"""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    id: str = ""
    base_url: str = "https://api.openai.com/v1"
    api_key: SecretStr = SecretStr("")

    def model_post_init(self, context: object) -> None:
        if not self.id or not self.api_key.get_secret_value().strip():
            raise SettingsError("Set [model].id and [model].api_key in harness.toml.")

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
            "OPENAI_API_KEY": self.api_key.get_secret_value().strip(),
            "OPENAI_BASE_URL": self.base_url,
        }


class SandboxConfig(BaseModel):
    """harness.toml 中 [sandbox] 表的结构。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    image: str = "xlaunch-worker:local"
    domain: str = "opensandbox:8090"
    protocol: Literal["http", "https"] = "http"
    api_key: SecretStr = SecretStr("")


class PathsConfig(BaseModel):
    """harness.toml 中 [paths] 表的结构。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    archives: Path
    skills: Path


class TomlSettings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", frozen=True, toml_file=HARNESS_CONFIG_FILE
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (TomlConfigSettingsSource(settings_cls),)


class PathsSettings(TomlSettings):
    paths: PathsConfig


class DatabaseConfig(BaseModel):
    path: Path = Path("data/db/harness.sqlite3")


class DatabaseSettings(TomlSettings):
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)


class AdminConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=1024)


class AdminSettings(TomlSettings):
    admin: AdminConfig


class Settings(PathsSettings):
    model: ModelConfig = Field(default_factory=ModelConfig)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)


async def _load_toml_settings[T: TomlSettings](settings_type: type[T]) -> T:
    try:
        await AsyncPath(HARNESS_CONFIG_FILE).stat()
        # Pydantic 的 TOML 加载器是同步的，在工作线程中调用它。
        return await asyncify(settings_type)()
    except FileNotFoundError as exc:
        raise HTTPException(
            503, "Create xlaunch/harness.toml from xlaunch/harness.toml.example."
        ) from exc
    except SettingsError as exc:
        logger.exception("Invalid harness.toml configuration.")
        raise HTTPException(503, str(exc)) from exc
    except (OSError, ValueError) as exc:
        logger.exception("Error occurred while loading harness.toml.")
        raise HTTPException(503, "Check the configuration in harness.toml.") from exc


@alru_cache(maxsize=1, ttl=SETTINGS_TTL_SECONDS)
async def load_settings() -> Settings:
    return await _load_toml_settings(Settings)


@alru_cache(maxsize=1, ttl=SETTINGS_TTL_SECONDS)
async def load_paths_config() -> PathsConfig:
    """存储操作可以独立于模型和沙箱配置使用。"""
    return (await _load_toml_settings(PathsSettings)).paths


@alru_cache(maxsize=1, ttl=SETTINGS_TTL_SECONDS)
async def load_admin_config() -> AdminConfig:
    return (await _load_toml_settings(AdminSettings)).admin


async def load_database_config() -> DatabaseConfig:
    return (await _load_toml_settings(DatabaseSettings)).database
