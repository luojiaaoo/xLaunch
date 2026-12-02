"""在沙箱内运行 MAF，并将模型文本和工具事件写入标准输出。"""

import os
from collections.abc import Awaitable, Callable
from uuid import uuid4

from agent_framework import (
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    create_harness_agent,
    function_middleware,
)
from agent_framework.openai import OpenAIChatCompletionClient
from anyio import Path, TemporaryDirectory
from asyncer import runnify

from xlaunch.schema.api import HarnessRequest
from xlaunch.schema.harness import REQUEST_FILE, WorkerEvent


def emit(event: WorkerEvent) -> None:
    # 用 ASCII 转义保留中文等字符，避免标准输出分块时切断 UTF-8 字符。
    print(event.model_dump_json(ensure_ascii=True), flush=True)


@function_middleware
async def stream_tool_invocation(
    context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]
) -> None:
    # 以工具真正执行为准发送事件，用 call_id 关联开始与结束。
    data = {"call_id": uuid4().hex, "name": context.function.name}
    emit(WorkerEvent(type="tool.started", data=data))
    try:
        await call_next()
    except Exception:
        emit(WorkerEvent(type="tool.completed", data={**data, "ok": False}))
        raise
    emit(WorkerEvent(type="tool.completed", data={**data, "ok": True}))


async def run(request: HarnessRequest, workspace: Path) -> None:
    # 初始文件和后续文件工具共用同一个工作区。
    store = FileSystemAgentFileStore(workspace)
    for file_name, content in request.files.items():
        await store.write(file_name, content, overwrite=False)

    client = OpenAIChatCompletionClient(
        model=os.environ["OPENAI_MODEL"],
        base_url=os.environ["OPENAI_BASE_URL"],
        api_key=os.environ["OPENAI_API_KEY"],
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
            middleware=[stream_tool_invocation],
        )
        async for update in agent.run(
            request.prompt, stream=True, session=agent.create_session()
        ):
            if update.text:
                emit(WorkerEvent(type="text.delta", data={"text": update.text}))
    finally:
        await client.close()

    # 模型客户端关闭后，通知服务端 Worker 已执行完毕。
    emit(WorkerEvent(type="worker.done"))


async def main() -> None:
    request = HarnessRequest.model_validate_json(await Path(REQUEST_FILE).read_bytes())
    # 每次运行都有独立工作区，退出时由临时目录上下文清理。
    async with TemporaryDirectory(prefix="xlaunch-workspace-") as workspace:
        await run(request, Path(workspace))


if __name__ == "__main__":
    runnify(main)()
