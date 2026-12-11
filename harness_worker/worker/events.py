"""通过 Worker 标准输出发送模型内容、工具调用和交付事件。"""

from collections.abc import Awaitable, Callable
from typing import Literal

from agent_framework import AgentResponseUpdate, Content, FunctionInvocationContext
from pydantic_core import to_jsonable_python

from harness_worker.protocol import WorkerEvent


def emit(event: WorkerEvent) -> None:
    # 用 ASCII 转义保留中文等字符，避免标准输出分块时切断 UTF-8 字符。
    print(event.model_dump_json(ensure_ascii=True), flush=True)


class ModelBlocks:
    """按内容类型缓冲相邻的流式更新。"""

    def __init__(self) -> None:
        self._block_type: Literal["reasoning", "content"] | None = None
        self._parts: list[str] = []
        self.last_content = ""

    def flush(self) -> None:
        if self._block_type is None:
            return
        text = "".join(self._parts)
        if self._block_type == "content" and text.strip():
            self.last_content = text
        field = "content" if self._block_type == "content" else "text"
        emit(WorkerEvent(type=self._block_type, data={field: text}))
        self._parts.clear()
        self._block_type = None

    def consume(self, update: AgentResponseUpdate) -> None:
        for content in update.contents:
            if content.type == "function_call":
                self.flush()
            if content.type not in {"text_reasoning", "text"} or not content.text:
                continue
            next_type = "reasoning" if content.type == "text_reasoning" else "content"
            if next_type != self._block_type:
                self.flush()
                self._block_type = next_type
            self._parts.append(content.text)
        if update.finish_reason is not None:
            self.flush()


async def stream_tool_invocation(
    context: FunctionInvocationContext,
    call_next: Callable[[], Awaitable[None]],
    *,
    blocked_reason: str | None = None,
) -> None:
    name = context.function.name
    call_id = context.metadata["call_id"]
    data = {"call_id": call_id, "name": name}
    arguments = to_jsonable_python(context.arguments)
    emit(WorkerEvent(type="tool.started", data={**data, "arguments": arguments}))
    if blocked_reason is not None:
        emit(
            WorkerEvent(
                type="tool.completed",
                data={
                    **data,
                    "status": "failed",
                    "result": blocked_reason,
                    "error": "ToolBlocked",
                },
            )
        )
        return
    try:
        await call_next()
    except Exception as exc:
        emit(
            WorkerEvent(
                type="tool.completed",
                data={
                    **data,
                    "status": "failed",
                    "result": str(exc) or type(exc).__name__,
                    "error": type(exc).__name__,
                },
            )
        )
        raise
    result = Content.from_function_result(call_id, result=context.result).result
    emit(
        WorkerEvent(
            type="tool.completed",
            data={**data, "status": "succeeded", "result": result},
        )
    )
