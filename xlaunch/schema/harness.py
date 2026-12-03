"""Harness 服务的运行标识和 SSE 事件类型。"""

from typing import Annotated, Literal

from pydantic import AfterValidator, JsonValue, StringConstraints

RunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
UserId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]
RunStatus = Literal["running", "completed", "failed", "cancelled"]


RESERVED_DIRECTORY_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"{device}{number}" for device in ("com", "lpt") for number in range(10)),
}


def validate_system_id(value: str) -> str:
    # 数据卷可以从不同宿主机挂载，系统 ID 始终使用可移植的目录名。
    if value in RESERVED_DIRECTORY_NAMES:
        raise ValueError("System ID is a reserved filename.")
    return value


SystemId = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$"),
    AfterValidator(validate_system_id),
]

# 服务传给路由的事件，由事件名和包含 run_id 的数据组成。
type RunEvent = tuple[str, dict[str, JsonValue]]
