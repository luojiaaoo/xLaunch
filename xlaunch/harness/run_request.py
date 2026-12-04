"""Harness 运行参数和沙箱依赖声明。"""

from os.path import normcase
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from harness_worker.protocol import RunRequest, validate_file_tree
from xlaunch.identifiers import RunId, UserId
from xlaunch.storage.run_files import is_archive_filename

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

    timeout_minutes: int = Field(
        default=3,
        ge=1,
        le=60,
        strict=True,
        description="Maximum worker execution time in minutes.",
    )
    init: HarnessInit | None = None
    skill_id: UUID | None = None
    run_id: RunId | None = None
    user_id: UserId | None = None

    @field_validator("output_files")
    @classmethod
    def validate_archive_paths(cls, paths: list[str] | None) -> list[str] | None:
        if paths is not None:
            if not all(
                is_archive_filename(part) for path in paths for part in path.split("/")
            ):
                raise ValueError("Output paths must use valid archive filenames.")
            names = {normcase(path).replace("\\", "/"): path for path in paths}
            if len(names) != len(paths):
                raise ValueError("Output paths must be unique.")
            validate_file_tree(names)
        return paths
