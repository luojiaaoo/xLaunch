"""沙箱 Worker 与 Harness 服务之间的事件模型。"""

from typing import Literal

from pydantic import BaseModel, Field, JsonValue

RUNTIME_DIR = "/runtime"
WORKSPACE_DIR = f"{RUNTIME_DIR}/workspace"

# 请求文件位于 Agent 工作区外，Worker 在启动 Agent 前读取并删除它。
REQUEST_FILE = f"{RUNTIME_DIR}/request.json"

# 服务传给路由的事件，由事件名和包含 run_id 的数据组成。
type RunEvent = tuple[str, dict[str, JsonValue]]


class WorkerEvent(BaseModel):
    """Worker 通过标准输出逐条发送的 JSON 事件。"""

    # worker.done 是内部结束标记，服务收到后还会检查 Worker 的退出码。
    type: Literal[
        "reasoning", "content", "tool.started", "tool.completed", "worker.done"
    ]
    data: dict[str, JsonValue] = Field(default_factory=dict)
