"""Worker 的 MAF 响应辅助函数。"""

from collections.abc import AsyncIterator

from agent_framework import (
    ChatContext,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    ResponseStream,
)


def finish_tool_loop(context: ChatContext, content: str | None = None) -> None:
    """设置正常结束的响应流，可附带 assistant 正文。"""

    async def updates() -> AsyncIterator[ChatResponseUpdate]:
        yield ChatResponseUpdate(
            contents=[Content.from_text(text=content)] if content is not None else None,
            role="assistant",
            finish_reason="stop",
        )

    context.result = ResponseStream(updates(), finalizer=ChatResponse.from_updates)
