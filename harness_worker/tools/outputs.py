"""结构化数据和工作区文件输出工具。"""

from collections.abc import Callable
from json import dumps
from pathlib import Path

from agent_framework import FunctionTool, tool
from asyncer import asyncify
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from pydantic import JsonValue
from referencing import Registry
from referencing.exceptions import Unresolvable

from harness_worker.protocol import WorkerEvent, WorkspacePath


def is_workspace_file(source: Path) -> bool:
    return source.resolve() == source and source.is_file()


def output_file_tool(
    workspace: Path,
    emit: Callable[[WorkerEvent], None],
    *,
    output_paths: list[str] | None = None,
) -> FunctionTool:
    root = workspace.resolve()
    remaining = set(output_paths or ())

    @tool
    async def output_file(path: WorkspacePath) -> str:
        """Submit one requested workspace file for download using its relative path."""
        if not await asyncify(is_workspace_file)(root / path):
            return f"Error: Workspace file not found: {path}."
        if path not in remaining:
            paths = dumps(sorted(remaining), ensure_ascii=False)
            return f"Error: This file is not pending. Remaining output paths: {paths}"
        remaining.remove(path)
        emit(WorkerEvent(type="output.file", data={"path": path}))
        return f"Submitted {path}."

    return output_file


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
