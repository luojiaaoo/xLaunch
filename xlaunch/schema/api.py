"""HTTP 请求和响应模型。"""

from json import dumps
from typing import Annotated

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
)

FileName = Annotated[str, StringConstraints(min_length=1, max_length=256)]
FileText = Annotated[str, StringConstraints(max_length=32_768)]


def validate_workspace_path(name: str) -> str:
    if any(part in {"", ".", ".."} for part in name.split("/")) or any(
        character in name for character in ("\\", ":", "\0")
    ):
        raise ValueError("File names must be relative workspace paths.")
    return name


WorkspacePath = Annotated[FileName, AfterValidator(validate_workspace_path)]
ArchivePaths = Annotated[list[WorkspacePath], Field(min_length=1, max_length=128)]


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
    archive_paths: ArchivePaths | None = Field(
        default=None,
        description="传入时，archive_files 必须归档这份工作区相对文件路径清单，顺序不限。",
    )
    output_schema: dict[str, JsonValue] | bool | None = Field(
        default=None, alias="schema"
    )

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
        # 例如 a 和 a/b.txt 不能共存，否则工作区初始化时 a 同时充当文件和目录。
        if any(other.startswith(name + "/") for name in files for other in files):
            raise ValueError("A file name cannot also be a directory.")
        return files
