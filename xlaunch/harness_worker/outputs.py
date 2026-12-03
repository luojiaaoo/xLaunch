"""供 Agent 提交结构化数据和归档工作区文件。"""

from collections.abc import Callable
from json import dumps
from pathlib import Path
from typing import Annotated

from agent_framework import FunctionTool, tool
from asyncer import asyncify
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from pydantic import Field, JsonValue
from referencing import Registry
from referencing.exceptions import Unresolvable

from xlaunch.schema.api import FileName, validate_workspace_path
from xlaunch.schema.harness import ArchiveName, WorkerEvent


def existing_workspace_files(workspace: Path, paths: list[str]) -> list[str]:
    root = workspace.resolve()
    unique_paths = list(dict.fromkeys(paths))
    for name in unique_paths:
        source = root / validate_workspace_path(name)
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"Workspace file not found: {name}")
    return unique_paths


def archive_tool(
    workspace: Path,
    emit: Callable[[WorkerEvent], None],
    *,
    archive_paths: list[str] | None = None,
) -> FunctionTool:
    filenames: set[str] = set()
    expected_paths = sorted(archive_paths) if archive_paths is not None else None

    @tool
    async def archive_files(
        paths: Annotated[list[FileName], Field(min_length=1, max_length=128)],
        filename: ArchiveName,
    ) -> list[str] | str:
        """Submit existing workspace files for a downloadable ZIP. Returns their relative paths or an error to retry."""
        if expected_paths is None:
            return "Error: The user has not requested any file artifacts."
        if sorted(paths) != expected_paths:
            return (
                "Error: paths must match the requested archive file list exactly. "
                f"Retry with these paths: {dumps(archive_paths, ensure_ascii=False)}"
            )
        try:
            existing = await asyncify(existing_workspace_files)(workspace, paths)
        except ValueError as exc:
            return (
                f"Error: {exc} Check the workspace file list and retry archive_files."
            )
        if filename in filenames:
            return (
                f"Error: {filename} already exists. Retry with a unique ZIP filename."
            )
        filenames.add(filename)
        emit(
            WorkerEvent(
                type="output.archive", data={"filename": filename, "paths": existing}
            )
        )
        return existing

    return archive_files


def structured_output_tool(
    schema: dict[str, JsonValue] | bool | None,
    emit: Callable[[WorkerEvent], None],
) -> FunctionTool:
    validator = (
        Draft202012Validator(schema, registry=Registry())
        if schema is not None
        else None
    )
    value_type = schema.get("type") if isinstance(schema, dict) else None
    object_schema = (
        schema
        if isinstance(schema, dict)
        and value_type == "object"
        # Agent Framework 的顶层参数检查只识别 properties 中的显式字段。
        and not (
            schema.get("additionalProperties") is False
            and schema.get("patternProperties")
        )
        else None
    )
    if object_schema is not None:
        parameters = object_schema
    else:
        parameters = {
            "type": "object",
            "properties": {
                "data": {
                    "type": value_type
                    or [
                        "object",
                        "array",
                        "integer",
                        "number",
                        "boolean",
                        "null",
                        "string",
                    ],
                    "description": "The result as a native JSON value matching the schema in the prompt.",
                }
            },
            "required": ["data"],
            "additionalProperties": False,
        }

    @tool(schema=parameters)
    async def output_structured_data(**arguments: JsonValue) -> str:
        """Submit the structured result as native JSON according to the tool parameters."""
        data = arguments if object_schema is not None else arguments["data"]
        dumps(data, allow_nan=False)
        if validator is not None:
            try:
                validator.validate(data)
            except (ValidationError, Unresolvable) as exc:
                return f"Error: Output does not match the JSON Schema: {exc}"
        emit(WorkerEvent(type="output.structured", data={"data": data}))
        return "Accepted the structured output."

    return output_structured_data
