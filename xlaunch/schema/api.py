"""HTTP 请求和响应模型。"""

from typing import Annotated
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from harness_worker.protocol import (
    FileText,
    WorkerRequest,
    WorkspacePath,
    validate_file_tree,
)


class SkillFiles(BaseModel):
    """按技能目录组织的 UTF-8 文件。"""

    model_config = ConfigDict(extra="forbid")

    files: Annotated[
        dict[WorkspacePath, FileText],
        Field(min_length=1, max_length=128),
        AfterValidator(validate_file_tree),
    ]

    @field_validator("files")
    @classmethod
    def require_skill_directories(cls, files: dict[str, str]) -> dict[str, str]:
        for path in files:
            directory, separator, _ = path.partition("/")
            if not separator or not files.get(f"{directory}/SKILL.md", "").strip():
                raise ValueError(
                    "Each skill directory must contain a non-empty SKILL.md."
                )
        return files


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


class HarnessRequest(WorkerRequest):
    """运行 Harness 所需的提示词、初始文件和依赖。"""

    init: HarnessInit | None = None
    skill_id: UUID | None = None
