"""服务端与沙箱 Worker 共用的请求、事件和路径。"""

from json import dumps
from typing import Annotated, Literal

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
)

RUNTIME_DIR = "/runtime"
WORKSPACE_DIR = f"{RUNTIME_DIR}/workspace"
SKILLS_DIR = f"{RUNTIME_DIR}/skills"
PYTHON_ENV = f"{RUNTIME_DIR}/.venv"

# 请求文件位于 Agent 工作区外，Worker 在启动 Agent 前读取并删除它。
REQUEST_FILE = f"{RUNTIME_DIR}/request.json"

FileName = Annotated[str, StringConstraints(min_length=1, max_length=256)]
FileText = Annotated[str, StringConstraints(max_length=32_768)]
ArchiveName = Annotated[
    str,
    StringConstraints(
        pattern=r'^[^.\s/\\:*?"<>|\x00-\x1f\x7f][^/\\:*?"<>|\x00-\x1f\x7f]{0,123}\.zip$'
    ),
]


def validate_workspace_path(name: str) -> str:
    if any(part in {"", ".", ".."} for part in name.split("/")) or any(
        character in name for character in ("\\", ":", "\0")
    ):
        raise ValueError("File names must be relative workspace paths.")
    return name


WorkspacePath = Annotated[FileName, AfterValidator(validate_workspace_path)]
ArchivePaths = Annotated[list[WorkspacePath], Field(min_length=1, max_length=128)]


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


class RunRequest(BaseModel):
    """HTTP 请求和沙箱请求共享的运行参数。"""

    model_config = ConfigDict(extra="forbid")

    prompt: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16_000)
    ]
    files: dict[FileName, FileText] = Field(default_factory=dict, max_length=8)
    archive_paths: ArchivePaths | None = Field(
        default=None,
        description="传入时，archive_files 必须归档这份工作区相对文件路径清单，顺序不限。",
    )
    output_schema: dict[str, JsonValue] | bool | None = Field(
        default=None, alias="schema"
    )
    mcp: Annotated[dict[McpServerName, McpServer], Field(max_length=8)] | None = None

    @field_validator("output_schema")
    @classmethod
    def valid_output_schema(
        cls, schema: dict[str, JsonValue] | bool | None
    ) -> dict[str, JsonValue] | bool | None:
        if schema is not None:
            if len(dumps(schema, ensure_ascii=False, allow_nan=False)) > 16_000:
                raise ValueError("JSON Schema must not exceed 16,000 characters.")
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError as exc:
                raise ValueError(f"Invalid JSON Schema: {exc.message}") from exc
        return schema

    @field_validator("archive_paths")
    @classmethod
    def unique_archive_paths(cls, paths: list[str] | None) -> list[str] | None:
        if paths is not None and len(set(paths)) != len(paths):
            raise ValueError("Archive paths must not contain duplicates.")
        return paths

    @field_validator("files")
    @classmethod
    def relative_paths(cls, files: dict[str, str]) -> dict[str, str]:
        # 请求里的路径统一使用 POSIX 相对路径，因为文件会写入 Linux 沙箱。
        for name in files:
            validate_workspace_path(name)
        return validate_file_tree(files)


class WorkerRequest(RunRequest):
    """Worker 启动时从沙箱请求文件读取的参数。"""

    attachments: list[WorkspacePath] | None = None


class ArchiveOutput(BaseModel):
    """Worker 确认存在、需要由 API 取回的工作区文件。"""

    filename: ArchiveName
    paths: ArchivePaths


class WorkerEvent(BaseModel):
    """Worker 通过标准输出逐条发送的 JSON 事件。"""

    # worker.done 是内部结束标记，服务收到后还会检查 Worker 的退出码。
    type: Literal[
        "reasoning",
        "content",
        "tool.started",
        "tool.completed",
        "output.structured",
        "output.archive",
        "worker.done",
    ]
    data: dict[str, JsonValue] = Field(default_factory=dict)
