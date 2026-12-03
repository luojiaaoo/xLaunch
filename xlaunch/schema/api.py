"""HTTP 请求和响应模型。"""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from harness_worker.protocol import RunRequest
from xlaunch.schema.harness import RunId, UserId


class InputUpload(BaseModel):
    run_id: RunId


class SkillRegistration(BaseModel):
    skill_id: UUID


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


class HarnessRequest(RunRequest):
    """运行 Harness 所需的提示词、初始文件和依赖。"""

    init: HarnessInit | None = None
    skill_id: UUID | None = None
    run_id: RunId | None = None
    user_id: UserId | None = None
