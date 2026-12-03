"""在沙箱内运行 MAF，并将完整的模型内容和工具事件写入标准输出。"""

import os
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from uuid import uuid4

from agent_framework import (
    Content,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    Message,
    create_harness_agent,
    function_middleware,
)
from agent_framework.openai import OpenAIChatCompletionClient
from anyio import Path, TemporaryDirectory
from asyncer import runnify
from pydantic_core import to_jsonable_python

from xlaunch.schema.api import HarnessRequest
from xlaunch.schema.harness import REQUEST_FILE, WorkerEvent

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

    block_type: Literal["reasoning", "content"] | None = None
    block_parts: list[str] = []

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
        call_id = uuid4().hex
        data = {"call_id": call_id, "name": context.function.name}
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
                "files when helpful. Workspace paths are relative. Summarize what you did."
            ),
            # 文件工具仅操作一次性工作区，当前接口可以直接执行这些工具。
            file_access_store=store,
            file_access_disable_readonly_tool_approval=True,
            file_access_disable_write_tool_approval=True,
            disable_mode=True,
            disable_file_memory=True,
            disable_web_search=True,
            shell_executor=None,
            middleware=[stream_tool_invocation],
        )
        async for update in agent.run(
            request.prompt, stream=True, session=agent.create_session()
        ):
            for content in update.contents:
                if content.type == "function_call":
                    flush_model_block()
                if content.type not in {"text_reasoning", "text"} or not content.text:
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
    # 每次运行都有独立工作区，退出时由临时目录上下文清理。
    async with TemporaryDirectory(prefix="xlaunch-workspace-") as workspace:
        await run(request, Path(workspace))


if __name__ == "__main__":
    runnify(main)()
