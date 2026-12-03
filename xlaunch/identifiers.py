"""系统、用户和 Harness 运行标识的格式校验。"""

from typing import Annotated

from pydantic import AfterValidator, StringConstraints

RunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
UserId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]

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
