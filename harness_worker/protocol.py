"""服务端与沙箱 Worker 共用的请求、事件和路径。"""

from json import dumps
from typing import Annotated, Literal, Self

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)

RUNTIME_DIR = "/runtime"
WORKSPACE_DIR = f"{RUNTIME_DIR}/workspace"
SKILLS_DIR = f"{RUNTIME_DIR}/skills"
PYTHON_ENV = f"{RUNTIME_DIR}/.venv"

# 请求文件位于 Agent 工作区外，Worker 在启动 Agent 前读取并删除它。
REQUEST_FILE = f"{RUNTIME_DIR}/request.json"

FileName = Annotated[str, StringConstraints(min_length=1, max_length=256)]
FileText = Annotated[str, StringConstraints(max_length=32_768)]


def validate_workspace_path(name: str) -> str:
    if any(part in {"", ".", ".."} for part in name.split("/")) or any(
        character in name for character in ("\\", ":", "\0")
    ):
        raise ValueError("File names must be relative workspace paths.")
    return name


WorkspacePath = Annotated[FileName, AfterValidator(validate_workspace_path)]
OutputFiles = Annotated[list[WorkspacePath], Field(min_length=1, max_length=128)]


def validate_file_tree[T](files: dict[str, T]) -> dict[str, T]:
    # 例如 a 和 a/b.txt 不能共存，否则写入时 a 同时充当文件和目录。
    if any(other.startswith(name + "/") for name in files for other in files):
        raise ValueError("A file name cannot also be a directory.")
    return files


McpServerName = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
]
HeaderName = Annotated[
    str,
    StringConstraints(max_length=128, pattern=r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$"),
]
HeaderValue = Annotated[
    str,
    StringConstraints(
        max_length=8192, pattern=r"^[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?$"
    ),
]
MCP_TRANSPORT_HEADERS = frozenset(
    {
        "accept",
        "connection",
        "content-length",
        "content-type",
        "host",
        "mcp-protocol-version",
        "mcp-session-id",
        "transfer-encoding",
    }
)


class McpServer(BaseModel):
    """当前运行要连接的 HTTP MCP 服务。"""

    model_config = ConfigDict(extra="forbid")

    url: AnyHttpUrl
    type: Literal["streamable-http", "sse"] = "streamable-http"
    headers: dict[HeaderName, HeaderValue] = Field(
        default_factory=dict, max_length=16, repr=False
    )

    @field_validator("url")
    @classmethod
    def validate_url(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if url.username is not None or url.password is not None:
            raise ValueError("Pass MCP credentials in headers.")
        return url

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, headers: dict[str, str]) -> dict[str, str]:
        names = {name.lower() for name in headers}
        if len(names) != len(headers):
            raise ValueError("MCP header names must be unique regardless of case.")
        if names & MCP_TRANSPORT_HEADERS:
            raise ValueError("MCP transport headers are managed by the client.")
        return headers


def strict_output_schema(schema: dict[str, JsonValue]) -> dict[str, JsonValue]:
    schema = schema.copy()
    value_type = schema.get("type")
    if value_type == "object" or (
        isinstance(value_type, list) and "object" in value_type
    ):
        properties = schema.setdefault("properties", {})
        if isinstance(properties, dict):
            schema["required"] = list(properties)
        schema["additionalProperties"] = False
    for keyword in ("properties", "$defs", "patternProperties"):
        if isinstance(fields := schema.get(keyword), dict):
            schema[keyword] = {
                name: strict_output_schema(field) if isinstance(field, dict) else field
                for name, field in fields.items()
            }
    if isinstance(items := schema.get("items"), dict):
        schema["items"] = strict_output_schema(items)
    if isinstance(variants := schema.get("anyOf"), list):
        schema["anyOf"] = [
            strict_output_schema(variant) if isinstance(variant, dict) else variant
            for variant in variants
        ]
    return schema


class RunRequest(BaseModel):
    """HTTP 请求和沙箱请求共享的运行参数。"""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "anyOf": [
                {
                    "required": ["output_files"],
                    "properties": {"output_files": {"type": "array"}},
                },
                {
                    "required": ["schema_properties"],
                    "properties": {"schema_properties": {"type": "object"}},
                },
            ]
        },
    )

    prompt: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16_000)
    ]
    output_files: OutputFiles | None = Field(
        default=None,
        description="需要逐个提交的工作区相对文件路径，顺序不限。",
    )
    schema_properties: dict[str, dict[str, JsonValue]] | None = Field(
        default=None,
        description="输出对象的 JSON Schema properties 映射。",
    )
    mcp: Annotated[dict[McpServerName, McpServer], Field(max_length=8)] | None = None

    @field_validator("schema_properties")
    @classmethod
    def validate_schema_properties(
        cls, properties: dict[str, dict[str, JsonValue]] | None
    ) -> dict[str, dict[str, JsonValue]] | None:
        if properties is not None:
            schema: dict[str, JsonValue] = {
                "type": "object",
                "properties": dict(properties),
            }
            if len(dumps(schema, ensure_ascii=False, allow_nan=False)) > 16_000:
                raise ValueError("JSON Schema must not exceed 16,000 characters.")
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError as exc:
                raise ValueError(f"Invalid JSON Schema: {exc.message}") from exc
        return properties

    @property
    def output_schema(self) -> dict[str, JsonValue] | None:
        if self.schema_properties is None:
            return None
        return strict_output_schema(
            {"type": "object", "properties": dict(self.schema_properties)}
        )

    @field_validator("output_files")
    @classmethod
    def unique_output_files(cls, paths: list[str] | None) -> list[str] | None:
        if paths is not None and len(set(paths)) != len(paths):
            raise ValueError("Output paths must not contain duplicates.")
        return paths

    @model_validator(mode="after")
    def require_output(self) -> Self:
        if self.output_files is None and self.schema_properties is None:
            raise ValueError(
                "Provide at least one of output_files or schema_properties."
            )
        return self


class WorkerRequest(RunRequest):
    """Worker 启动时从沙箱请求文件读取的参数。"""

    attachments: list[WorkspacePath] | None = None


class OutputFile(BaseModel):
    """Worker 确认存在、需要由 API 取回的单个工作区文件。"""

    path: WorkspacePath


class WorkerModelError(BaseModel):
    reason: Annotated[str, StringConstraints(min_length=1)]


class WorkerEvent(BaseModel):
    """Worker 通过标准输出逐条发送的 JSON 事件。"""

    # worker.done、worker.abandoned 和 worker.interrupted 是内部结束标记，服务收到后还会检查退出码。
    type: Literal[
        "reasoning",
        "content",
        "tool.started",
        "tool.completed",
        "output.structured",
        "output.file",
        "worker.model_error",
        "worker.abandoned",
        "worker.interrupted",
        "worker.done",
    ]
    data: dict[str, JsonValue] = Field(default_factory=dict)
