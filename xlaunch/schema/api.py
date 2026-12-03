"""HTTP 请求和响应模型。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

FileName = Annotated[str, StringConstraints(min_length=1, max_length=256)]
FileText = Annotated[str, StringConstraints(max_length=32_768)]

PythonPackage = Annotated[
    str,
    StringConstraints(
        max_length=256,
        pattern=(
            r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9._,-]+\])?"
            r"(?: *(?:===|==|~=|!=|<=|>=|<|>) *[A-Za-z0-9.*+!_-]+"
            r"(?: *, *(?:===|==|~=|!=|<=|>=|<|>) *[A-Za-z0-9.*+!_-]+)*)?$"
        ),
    ),
]
AptPackage = Annotated[
    str,
    StringConstraints(
        max_length=256,
        pattern=r"^[a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?(?:=[A-Za-z0-9.+:~_-]+)?$",
    ),
]
NpmPackage = Annotated[
    str,
    StringConstraints(
        max_length=256,
        pattern=(
            r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
            r"(?:@[A-Za-z0-9*^~<>=][A-Za-z0-9.*+^~<>=| _-]*)?$"
        ),
    ),
]


class HarnessInit(BaseModel):
    """在当前沙箱中预装的依赖。"""

    model_config = ConfigDict(extra="forbid")

    apt: list[AptPackage] = Field(default_factory=list, max_length=32)
    python: list[PythonPackage] = Field(default_factory=list, max_length=32)
    npm: list[NpmPackage] = Field(default_factory=list, max_length=32)


class HarnessRequest(BaseModel):
    """运行 Harness 所需的提示词、初始文件和依赖。"""

    model_config = ConfigDict(extra="forbid")

    prompt: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16_000)
    ]
    files: dict[FileName, FileText] = Field(default_factory=dict, max_length=8)
    init: HarnessInit | None = None

    @field_validator("files")
    @classmethod
    def relative_paths(cls, files: dict[str, str]) -> dict[str, str]:
        # 请求里的路径统一使用 POSIX 相对路径，因为文件会写入 Linux 沙箱。
        for name in files:
            if any(part in {"", ".", ".."} for part in name.split("/")) or any(
                character in name for character in ("\\", ":", "\0")
            ):
                raise ValueError("File names must be relative workspace paths.")
        # 例如 a 和 a/b.txt 不能共存，否则工作区初始化时 a 同时充当文件和目录。
        if any(other.startswith(name + "/") for name in files for other in files):
            raise ValueError("A file name cannot also be a directory.")
        return files
