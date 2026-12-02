"""Harness 二级路由及 HTTP 流式响应。"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.sse import EventSourceResponse, ServerSentEvent

from xlaunch.schema.api import HarnessRequest
from xlaunch.service import HarnessRun
from xlaunch.setting import Settings, load_settings

router = APIRouter(tags=["harness"])


async def start_harness(
    request: HarnessRequest, settings: Annotated[Settings, Depends(load_settings)]
) -> AsyncIterator[HarnessRun]:
    run = HarnessRun(request, settings)
    try:
        yield run
    finally:
        # 请求依赖与响应同寿命，客户端提前断开时也会执行清理。
        await run.close()


@router.post("/harness", response_class=EventSourceResponse)
async def harness(
    run: Annotated[HarnessRun, Depends(start_harness)],
) -> AsyncIterator[ServerSentEvent]:
    # 在 HTTP 边界把服务事件编码成 SSE。
    async for event, data in run.events():
        yield ServerSentEvent(event=event, data=data)
