"""在沙箱内推进任务目标，并通过标准输出发送模型内容和交付事件。"""

import os
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from json import dumps
from pathlib import Path as SyncPath
from typing import Any, Literal

from agent_framework import (
    Content,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    Message,
    MiddlewareTermination,
    SkillsProvider,
    TodoProvider,
    create_harness_agent,
    function_middleware,
)
from agent_framework.openai import OpenAIChatCompletionClient
from anyio import Path
from asyncer import runnify
from pydantic_core import to_jsonable_python

from harness_worker.protocol import (
    REQUEST_FILE,
    SKILLS_DIR,
    WORKSPACE_DIR,
    OutputFile,
    WorkerEvent,
    WorkerRequest,
)
from harness_worker.tools.control import RunControl
from harness_worker.tools.mcp import connect_mcp_tool
from harness_worker.tools.outputs import output_file_tool, structured_output_tool
from harness_worker.tools.shell import shell_tool

REASONING_FIELD = "provider_reasoning_field"


def emit(event: WorkerEvent) -> None:
    # 用 ASCII 转义保留中文等字符，避免标准输出分块时切断 UTF-8 字符。
    print(event.model_dump_json(ensure_ascii=True), flush=True)


def parse_reasoning(message: object, contents: list[Content]) -> list[Content]:
    for field in ("reasoning_content", "reasoning"):
        value = getattr(message, field, None)
        if isinstance(value, str) and value:
            return [
                Content.from_text_reasoning(
                    text=value, additional_properties={REASONING_FIELD: field}
                ),
                *contents,
            ]
    return contents


def prepare_reasoning(
    message: Message, prepared: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    fields: dict[str, str] = {}
    for content in message.contents:
        if content.type != "text_reasoning" or not content.text:
            continue
        field = content.additional_properties.get(REASONING_FIELD)
        if field is None:
            continue
        # Chat Completions 客户端把思考文本转成独立消息。将它放回服务商字段。
        reasoning_message = [{"type": "text", "text": content.text}]
        for index, item in enumerate(prepared):
            if (
                item.get("role") == "assistant"
                and item.get("content") in (content.text, reasoning_message)
                and "tool_calls" not in item
            ):
                prepared.pop(index)
                break
        fields[field] = fields.get(field, "") + content.text
    if fields:
        if not prepared:
            prepared.append({"role": "assistant", "content": ""})
        target = next((item for item in prepared if "tool_calls" in item), prepared[-1])
        target.update(fields)
    return prepared


async def run(request: WorkerRequest, workspace: Path) -> None:
    store = FileSystemAgentFileStore(workspace)
    prompt = request.prompt
    if request.attachments:
        prompt += (
            "\n\nThe user uploaded the following attachments. They are already in "
            "the working directory at these relative paths. Use them as input for the task.\n"
            + dumps(request.attachments, ensure_ascii=False)
        )
    pending_outputs: dict[str, str] = {}
    remaining_files = set(request.output_files or ())
    if request.output_files is not None:
        paths = dumps(request.output_files, ensure_ascii=False)
        pending_outputs["output.file"] = f"Submit the requested output files: {paths}"
        prompt += (
            "\n\nBefore finishing, call output_file once for each of the following "
            "workspace-relative paths. Submit each file once after writing its final contents. "
            "If the tool reports an error, check the file and retry.\n" + paths
        )
    else:
        prompt += (
            "\n\nThe user has not requested output files. Do not call output_file."
        )
    output_schema = request.output_schema
    if output_schema is not None:
        pending_outputs["output.structured"] = "Submit valid structured output."
        prompt += (
            "\n\nAfter completing the task and submitting any requested files, call "
            "output_structured_data using its native JSON arguments. Submit an object "
            "matching the following JSON Schema.\n"
            + dumps(output_schema, ensure_ascii=False)
        )

    block_type: Literal["reasoning", "content"] | None = None
    block_parts: list[str] = []

    def emit_output(event: WorkerEvent) -> None:
        emit(event)
        if event.type == "output.file":
            remaining_files.remove(OutputFile.model_validate(event.data).path)
            if remaining_files:
                paths = dumps(sorted(remaining_files), ensure_ascii=False)
                pending_outputs[event.type] = (
                    f"Submit the remaining output files: {paths}"
                )
                return
        pending_outputs.pop(event.type, None)

    output_file = output_file_tool(
        SyncPath(workspace),
        emit_output,
        output_files=request.output_files,
    )
    structured_output = structured_output_tool(output_schema, emit_output)
    shell = shell_tool(SyncPath(workspace))
    todos = TodoProvider()
    control = RunControl()
    private_tools = {output_file.name, structured_output.name, control.give_up.name}
    skills_provider = None
    skill_instructions = ""
    if await Path(SKILLS_DIR).is_dir():
        skills_provider = SkillsProvider.from_paths(
            SKILLS_DIR,
            disable_load_skill_approval=True,
            disable_read_skill_resource_approval=True,
            script_extensions=(),
        )
        skill_instructions = (
            f"\n\nSkill files are under {SKILLS_DIR}/<skill-name>. "
            "Use run_shell with absolute paths to access skill files outside the workspace."
        )

    def flush_model_block() -> None:
        nonlocal block_type
        if block_type is not None:
            field = "content" if block_type == "content" else "text"
            emit(WorkerEvent(type=block_type, data={field: "".join(block_parts)}))
            block_parts.clear()
            block_type = None

    @function_middleware
    async def stream_tool_invocation(
        context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        flush_model_block()
        if control.abandoned:
            context.result = "The goal has already been abandoned."
            return
        name = context.function.name
        if name in private_tools or name.startswith("todos_"):
            await call_next()
            if name == control.give_up.name and control.abandoned:
                raise MiddlewareTermination("Goal abandoned.")
            return
        call_id = context.metadata["call_id"]
        data = {"call_id": call_id, "name": name}
        arguments = to_jsonable_python(context.arguments)
        emit(WorkerEvent(type="tool.started", data={**data, "arguments": arguments}))
        try:
            await call_next()
        except Exception as exc:
            emit(
                WorkerEvent(
                    type="tool.completed",
                    data={
                        **data,
                        "ok": False,
                        "result": None,
                        "error": type(exc).__name__,
                    },
                )
            )
            raise
        result = Content.from_function_result(call_id, result=context.result).result
        emit(
            WorkerEvent(
                type="tool.completed", data={**data, "ok": True, "result": result}
            )
        )

    client = OpenAIChatCompletionClient(
        model=os.environ["OPENAI_MODEL"],
        base_url=os.environ["OPENAI_BASE_URL"],
        api_key=os.environ.pop("OPENAI_API_KEY"),
        response_parser=parse_reasoning,
        message_preparer=prepare_reasoning,
        function_invocation_configuration={
            # 分别限制模型往返次数和工具调用次数。
            "max_iterations": 12,
            "max_function_calls": 30,
        },
    )
    async with AsyncExitStack() as connections:
        connections.push_async_callback(client.close)
        mcp_tools = [
            await connect_mcp_tool(connections, name, config)
            for name, config in (request.mcp or {}).items()
        ]
        agent = create_harness_agent(
            client,
            name="xLaunch",
            agent_instructions=(
                "Complete the user's task. Use the workspace tools to inspect and edit "
                "files and run_shell to execute Bash commands. Workspace paths are relative. "
                "\n\nDeliver all user-facing results through the output tools. Submit each "
                "requested file with output_file and submit structured results with "
                "output_structured_data. Follow the requested file paths and JSON Schema "
                "when provided. If neither is provided and the user needs a result, submit "
                "it through output_structured_data using its data argument. "
                "After submitting the deliverables, use the final reply only for a concise "
                "Markdown numbered list of the steps you took, in order. Keep deliverable "
                "contents in the tool outputs. Refer to files by their workspace-relative paths. "
                "The client receives the download links separately."
                "\n\nTrack the requirements of multi-step tasks with the todo tools. Verify the "
                "original request, finish the open todos, and submit all required outputs. "
                "Keep working on missing deliverables while a reasonable approach remains. "
                "Investigate failures, fix recoverable errors, and try viable alternatives. "
                "Use give_up only as a last resort when a concrete blocker makes the goal "
                "impossible to complete in this run after all reasonable recovery attempts. "
                "Include the blocker and remaining work in the numbered reply, then call "
                "give_up on its own."
                "\n\nRun Python commands with uv from the workspace. If a skill uses python or "
                "python3 directly, use uv run python with the same arguments. "
                "For packages needed beyond the preinstalled environment, create a workspace "
                "virtual environment with uv venv and install into it with uv pip install."
                + skill_instructions
            ),
            skills_provider=skills_provider,
            # 文件工具仅操作一次性工作区，当前接口可以直接执行这些工具。
            file_access_store=store,
            file_access_disable_readonly_tool_approval=True,
            file_access_disable_write_tool_approval=True,
            todo_provider=todos,
            disable_mode=True,
            disable_file_memory=True,
            disable_web_search=True,
            tools=[output_file, structured_output, control.give_up, shell, *mcp_tools],
            middleware=[stream_tool_invocation],
        )
        session = agent.create_session()
        while True:
            async for update in agent.run(prompt, stream=True, session=session):
                for content in update.contents:
                    if content.type == "function_call":
                        flush_model_block()
                    if (
                        content.type not in {"text_reasoning", "text"}
                        or not content.text
                    ):
                        continue
                    next_type = (
                        "reasoning" if content.type == "text_reasoning" else "content"
                    )
                    if next_type != block_type:
                        flush_model_block()
                        block_type = next_type
                    block_parts.append(content.text)
                if update.finish_reason is not None:
                    flush_model_block()
            flush_model_block()
            if control.abandoned or not pending_outputs:
                break

            items = await todos.store.load_items(session, source_id=todos.source_id)
            pending_todos = [
                f"Todo #{item.id}: {item.title}"
                + (f" ({item.description})" if item.description else "")
                for item in items
                if not item.is_complete
            ]
            prompt = (
                "The goal is still open. Continue from your current progress. Remaining work:\n- "
                + "\n- ".join([*pending_outputs.values(), *pending_todos])
            )
    # 模型和 MCP 客户端关闭后，通知服务端 Worker 已执行完毕。
    emit(WorkerEvent(type="worker.done"))


async def main() -> None:
    # 沙箱镜像为工作区设置了共享组，让 Shell 可以访问 Worker 创建的目录。
    os.umask(0o002)
    request_path = Path(REQUEST_FILE)
    try:
        request_data = await request_path.read_bytes()
    finally:
        # 请求文件只用于启动，即使读取失败也尝试删除。
        await request_path.unlink(missing_ok=True)
    request = WorkerRequest.model_validate_json(request_data)
    # 每次请求独占一个沙箱，工作区随沙箱销毁。
    await run(request, Path(WORKSPACE_DIR))


if __name__ == "__main__":
    runnify(main)()
