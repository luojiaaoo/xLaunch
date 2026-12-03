"""Harness 服务的运行标识和 SSE 事件类型。"""

from typing import Annotated

from pydantic import JsonValue, StringConstraints

RunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]

# 服务传给路由的事件，由事件名和包含 run_id 的数据组成。
type RunEvent = tuple[str, dict[str, JsonValue]]
