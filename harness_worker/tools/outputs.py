"""结构化数据和工作区文件输出工具。"""

from collections.abc import Callable
from json import dumps
from pathlib import Path
from typing import Any, override

from agent_framework import FunctionTool, tool
from asyncer import asyncify
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from pydantic import JsonValue
from referencing import Registry
from referencing.exceptions import Unresolvable

from harness_worker.protocol import WorkerEvent, WorkspacePath


class StrictOutputTool(FunctionTool):
    @override
    def to_json_schema_spec(self) -> dict[str, Any]:
        spec = super().to_json_schema_spec()
        spec["function"]["strict"] = True
        return spec


def is_workspace_file(source: Path) -> bool:
    return source.resolve() == source and source.is_file()


def output_file_tool(
    workspace: Path,
    emit: Callable[[WorkerEvent], None],
    *,
    output_files: list[str] | None = None,
) -> FunctionTool:
    root = workspace.resolve()
    remaining = set(output_files or ())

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
    schema: dict[str, JsonValue] | None,
    emit: Callable[[WorkerEvent], None],
) -> FunctionTool:
    validator = (
        Draft202012Validator(schema, registry=Registry())
        if schema is not None
        else None
    )

    async def output_structured_data(**arguments: JsonValue) -> str:
        data = arguments if schema is not None else arguments["data"]
        dumps(data, allow_nan=False)
        if validator is not None:
            try:
                validator.validate(data)
            except (ValidationError, Unresolvable) as exc:
                return f"Error: Output does not match the JSON Schema: {exc}"
        emit(WorkerEvent(type="output.structured", data={"data": data}))
        return "Accepted the structured output."

    if schema is not None:
        return StrictOutputTool(
            name="output_structured_data",
            description="Submit the structured result as a JSON object.",
            func=output_structured_data,
            input_model=schema,
        )
    return FunctionTool(
        name="output_structured_data",
        description="Submit the structured result as native JSON in the data parameter.",
        func=output_structured_data,
        input_model={
            "type": "object",
            "properties": {"data": {}},
            "required": ["data"],
            "additionalProperties": False,
        },
    )
