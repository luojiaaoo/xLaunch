"""在沙箱内推进任务目标，并通过标准输出发送模型内容和交付事件。"""

import os
from collections.abc import Awaitable, Callable
from json import dumps
from pathlib import Path as SyncPath
from typing import Any, Literal

from agent_framework import (
    Content,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    Message,
    MiddlewareTermination,
    TodoProvider,
    create_harness_agent,
    function_middleware,
    tool,
)
from agent_framework.openai import OpenAIChatCompletionClient
from anyio import Path
from asyncer import runnify
from pydantic_core import to_jsonable_python

from xlaunch.harness_worker.outputs import archive_tool, structured_output_tool
from xlaunch.schema.api import HarnessRequest
from xlaunch.schema.harness import REQUEST_FILE, WORKSPACE_DIR, WorkerEvent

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


async def run(request: HarnessRequest, workspace: Path) -> None:
    # 初始文件和后续文件工具共用同一个工作区。
    store = FileSystemAgentFileStore(workspace)
    for file_name, content in request.files.items():
        await store.write(file_name, content, overwrite=False)

    prompt = request.prompt
    pending_outputs: dict[str, str] = {}
    if request.archive_paths is not None:
        paths = dumps(request.archive_paths, ensure_ascii=False)
        pending_outputs["output.archive"] = f"Archive the requested files: {paths}"
        prompt += (
            "\n\nBefore finishing, you must call archive_files successfully. Pass exactly "
            "the following workspace-relative paths in a single call. The order may vary. "
            "The tool rejects missing files and any added, omitted, or repeated path. "
            "If it reports an error, check the files and retry.\n" + paths
        )
    else:
        prompt += (
            "\n\nThe user has not requested file artifacts. Do not call archive_files."
        )
    if request.output_schema is not None:
        pending_outputs["output.structured"] = "Submit valid structured output."
        prompt += (
            "\n\nAfter completing the task and any requested archives, you must call "
            "output_structured_data using its native JSON arguments. Submit a value "
            "matching the following JSON Schema.\n"
            + dumps(request.output_schema, ensure_ascii=False)
        )

    block_type: Literal["reasoning", "content"] | None = None
    block_parts: list[str] = []

    def emit_output(event: WorkerEvent) -> None:
        emit(event)
        pending_outputs.pop(event.type, None)

    archive = archive_tool(
        SyncPath(workspace), emit_output, archive_paths=request.archive_paths
    )
    structured_output = structured_output_tool(request.output_schema, emit_output)
    todos = TodoProvider()
    goal_abandoned = False

    @tool
    async def give_up() -> str:
        """End the run when progress is blocked and the goal cannot be fulfilled."""
        nonlocal goal_abandoned
        goal_abandoned = True
        return "Goal abandoned."

    private_tools = {archive.name, structured_output.name, give_up.name}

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
        if goal_abandoned:
            context.result = "The goal has already been abandoned."
            return
        name = context.function.name
        if name in private_tools or name.startswith("todos_"):
            await call_next()
            if name == give_up.name and goal_abandoned:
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
    try:
        agent = create_harness_agent(
            client,
            name="xLaunch",
            agent_instructions=(
                "Complete the user's task. Use the workspace tools to inspect and edit "
                "files when helpful. Workspace paths are relative. Summarize what you did. "
                "Refer to archives by filename. The client receives their download links separately."
                "\n\nTrack the requirements of multi-step tasks with the todo tools. Verify the "
                "original request, finish the open todos, and submit all required outputs. "
                "If a blocker prevents further progress after reasonable attempts, explain "
                "the blocker and remaining work to the user and call give_up on its own to "
                "end the run."
                "\n\nRun Python commands with uv from the workspace. If a skill uses python or "
                "python3 directly, use uv run python with the same arguments. "
                "Install Python packages with uv pip install."
            ),
            # 文件工具仅操作一次性工作区，当前接口可以直接执行这些工具。
            file_access_store=store,
            file_access_disable_readonly_tool_approval=True,
            file_access_disable_write_tool_approval=True,
            todo_provider=todos,
            disable_mode=True,
            disable_file_memory=True,
            disable_web_search=True,
            shell_executor=None,
            tools=[archive, structured_output, give_up],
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
            if goal_abandoned or not pending_outputs:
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
    finally:
        await client.close()

    # 模型客户端关闭后，通知服务端 Worker 已执行完毕。
    emit(WorkerEvent(type="worker.done"))


async def main() -> None:
    request_path = Path(REQUEST_FILE)
    try:
        request_data = await request_path.read_bytes()
    finally:
        # 请求文件只用于启动，即使读取失败也尝试删除。
        await request_path.unlink(missing_ok=True)
    request = HarnessRequest.model_validate_json(request_data)
    # 每次请求独占一个沙箱，工作区随沙箱销毁。
    await run(request, Path(WORKSPACE_DIR))


if __name__ == "__main__":
    runnify(main)()
