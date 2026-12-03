"""沙箱 Worker 与 Harness 服务之间的事件模型。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, JsonValue, StringConstraints

from xlaunch.schema.api import ArchivePaths

RUNTIME_DIR = "/runtime"
WORKSPACE_DIR = f"{RUNTIME_DIR}/workspace"
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
ArchiveName = Annotated[
    str,
    StringConstraints(
        pattern=r'^[^.\s/\\:*?"<>|\x00-\x1f\x7f][^/\\:*?"<>|\x00-\x1f\x7f]{0,123}\.zip$'
    ),
]
RunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]

# 请求文件位于 Agent 工作区外，Worker 在启动 Agent 前读取并删除它。
REQUEST_FILE = f"{RUNTIME_DIR}/request.json"

# 服务传给路由的事件，由事件名和包含 run_id 的数据组成。
type RunEvent = tuple[str, dict[str, JsonValue]]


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
