"""为本次运行注册交付工具并跟踪待提交项。"""

from json import dumps
from pathlib import Path

from agent_framework import FunctionTool
from pydantic import JsonValue

from harness_worker.protocol import WorkerEvent, WorkerRequest
from harness_worker.tools.outputs import output_file_tool, structured_output_tool

from .events import emit


class Deliverables:
    def __init__(self, request: WorkerRequest, workspace: Path) -> None:
        self.pending: dict[str, str] = {}
        self.tools: list[FunctionTool] = []
        self.prompt_suffix = ""
        self._remaining_files = set(request.output_files or ())

        if request.output_files is not None:
            self.tools.append(
                output_file_tool(
                    workspace, self._submit_file, output_files=request.output_files
                )
            )
            paths = dumps(request.output_files, ensure_ascii=False)
            self.pending["output.file"] = f"Submit the requested output files: {paths}"
            self.prompt_suffix += (
                "\n\nBefore finishing, call output_file once for each of the following "
                "workspace-relative paths. Submit each file once after writing its final contents. "
                "If the tool reports an error, check the file and retry.\n" + paths
            )
        output_schema = request.output_schema
        if output_schema is not None:
            self.tools.append(
                structured_output_tool(output_schema, self._submit_structured_output)
            )
            self.pending["output.structured"] = "Submit valid structured output."
            self.prompt_suffix += (
                "\n\nAfter completing the task and submitting any requested files, call "
                "output_structured_data using its native JSON arguments. Submit an object "
                "matching the following JSON Schema.\n"
                + dumps(output_schema, ensure_ascii=False)
            )

    def _submit_file(self, path: str) -> None:
        emit(WorkerEvent(type="output.file", data={"path": path}))
        self._remaining_files.remove(path)
        if self._remaining_files:
            paths = dumps(sorted(self._remaining_files), ensure_ascii=False)
            self.pending["output.file"] = f"Submit the remaining output files: {paths}"
            return
        self.pending.pop("output.file", None)

    def _submit_structured_output(self, data: dict[str, JsonValue]) -> None:
        emit(WorkerEvent(type="output.structured", data={"data": data}))
        self.pending.pop("output.structured", None)
