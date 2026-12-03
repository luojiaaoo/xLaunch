"""Harness 二级路由及 HTTP 流式响应。"""

from collections.abc import AsyncIterator
from json import dumps
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from harness_worker.protocol import ArchiveName
from xlaunch.schema.api import HarnessRequest, SkillRegistration
from xlaunch.schema.harness import RunId
from xlaunch.service import HarnessRun
from xlaunch.service.harness.archives import find_archive
from xlaunch.service.harness.skills import (
    MAX_SKILL_BYTES,
    InvalidSkillUpload,
    load_skills,
    save_skills,
)
from xlaunch.setting import Settings, load_settings

router = APIRouter(tags=["harness"])


async def start_harness(
    request: HarnessRequest, settings: Annotated[Settings, Depends(load_settings)]
) -> AsyncIterator[HarnessRun]:
    skills = None
    if request.skill_id is not None:
        skills = await load_skills(request.skill_id)
        if skills is None:
            raise HTTPException(status_code=404, detail="Skill files not found")
    run_id = uuid4().hex
    # 运行上下文与请求同寿命，客户端提前断开时也会清理沙箱。
    async with HarnessRun.start(request, settings, run_id=run_id, skills=skills) as run:
        yield run


@router.post(
    "/harness/skills",
    status_code=status.HTTP_201_CREATED,
    max_body_size=MAX_SKILL_BYTES + 64 * 1024,
)
async def register_skills(file: Annotated[UploadFile, File()]) -> SkillRegistration:
    content = await file.read(MAX_SKILL_BYTES + 1)
    if len(content) > MAX_SKILL_BYTES:
        raise HTTPException(status_code=413, detail="Skill upload exceeds 32 MiB.")
    try:
        skill_id = await save_skills(file.filename or "", content)
    except InvalidSkillUpload as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return SkillRegistration(skill_id=skill_id)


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
