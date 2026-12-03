"""Harness 二级路由及 HTTP 流式响应。"""

from collections.abc import AsyncIterator
from json import dumps
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from xlaunch.schema.api import HarnessRequest
from xlaunch.schema.harness import ArchiveName, RunId
from xlaunch.service import HarnessRun
from xlaunch.service.harness.archives import find_archive
from xlaunch.setting import Settings, load_settings

router = APIRouter(tags=["harness"])


async def start_harness(
    request: HarnessRequest, settings: Annotated[Settings, Depends(load_settings)]
) -> AsyncIterator[HarnessRun]:
    # 运行上下文与请求同寿命，客户端提前断开时也会清理沙箱。
    async with HarnessRun.start(request, settings) as run:
        yield run


@router.post("/harness", response_class=EventSourceResponse)
async def harness(
    run: Annotated[HarnessRun, Depends(start_harness)],
) -> AsyncIterator[ServerSentEvent]:
    # 在 HTTP 边界显式序列化 JSON，保留 UTF-8 中文。
    async for event, data in run.events():
        yield ServerSentEvent(event=event, raw_data=dumps(data, ensure_ascii=False))


@router.get("/harness/archives/{run_id}/{filename}", response_class=FileResponse)
async def download_archive(run_id: RunId, filename: ArchiveName) -> FileResponse:
    path = await find_archive(run_id, filename)
    if path is None:
        raise HTTPException(status_code=404, detail="Archive not found")
    return FileResponse(
        path,
        media_type="application/zip",
        filename=filename,
        headers={"Cache-Control": "private, no-store"},
    )
