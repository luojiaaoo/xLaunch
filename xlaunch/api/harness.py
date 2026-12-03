"""Harness 二级路由及 HTTP 流式响应。"""

from collections.abc import AsyncIterator
from functools import partial
from json import dumps
from typing import Annotated
from uuid import UUID, uuid4

from anyio import CancelScope
from asyncer import asyncify
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel

from harness_worker.protocol import ArchiveName, validate_file_tree
from xlaunch.api.auth import SystemDep
from xlaunch.api.database import DatabaseDep
from xlaunch.api.downloads import (
    archive_download,
    input_download,
    skill_download,
)
from xlaunch.db.run_records import cancel_record, create_record, record_event
from xlaunch.harness.run_request import HarnessRequest
from xlaunch.harness.runner import HarnessRun
from xlaunch.identifiers import RunId
from xlaunch.settings import Settings, load_settings
from xlaunch.storage.run_files import (
    MAX_INPUT_BYTES,
    MAX_INPUT_FILES,
    InvalidInputUpload,
    find_inputs,
    save_inputs,
)
from xlaunch.storage.skills import (
    MAX_SKILL_BYTES,
    InvalidSkillUpload,
    load_skills,
    save_skills,
)

router = APIRouter(tags=["harness"])


class InputUpload(BaseModel):
    run_id: RunId


class SkillRegistration(BaseModel):
    skill_id: UUID


async def start_harness(
    request: HarnessRequest,
    system_id: SystemDep,
    engine: DatabaseDep,
    settings: Annotated[Settings, Depends(load_settings)],
) -> AsyncIterator[HarnessRun]:
    skills = None
    if request.skill_id is not None:
        skills = await load_skills(system_id, request.skill_id)
        if skills is None:
            raise HTTPException(status_code=404, detail="Skill files not found")
    run_id = request.run_id or uuid4().hex
    inputs = {}
    if request.run_id is not None:
        inputs = await find_inputs(system_id, run_id)
        if inputs is None:
            raise HTTPException(status_code=404, detail="Input files not found")
        if inputs.keys() & request.files.keys():
            raise HTTPException(
                status_code=422, detail="Input and inline filenames overlap."
            )
        try:
            validate_file_tree({**inputs, **request.files})
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    record_id = None
    try:
        with CancelScope(shield=True):
            record_id = await asyncify(create_record)(
                engine, system_id, run_id, request, list(inputs)
            )
        # 运行上下文与请求同寿命，客户端提前断开时也会清理沙箱。
        async with HarnessRun.start(
            request,
            settings,
            system_id=system_id,
            run_id=run_id,
            record=partial(record_event, engine, record_id),
            skills=skills,
            inputs=inputs,
        ) as run:
            yield run
    finally:
        if record_id is not None:
            with CancelScope(shield=True):
                await asyncify(cancel_record)(engine, record_id)


@router.post(
    "/harness/input",
    status_code=status.HTTP_201_CREATED,
    max_body_size=MAX_INPUT_BYTES + 256 * 1024,
)
async def upload_inputs(
    files: Annotated[list[UploadFile], File(min_length=1, max_length=MAX_INPUT_FILES)],
    system_id: SystemDep,
) -> InputUpload:
    if sum(file.size or 0 for file in files) > MAX_INPUT_BYTES:
        raise HTTPException(status_code=413, detail="Input upload exceeds 32 MiB.")
    try:
        run_id = await save_inputs(
            system_id, [(file.filename or "", file.file) for file in files]
        )
    except InvalidInputUpload as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return InputUpload(run_id=run_id)


@router.post(
    "/harness/skills",
    status_code=status.HTTP_201_CREATED,
    max_body_size=MAX_SKILL_BYTES + 64 * 1024,
)
async def register_skills(
    file: Annotated[UploadFile, File()], system_id: SystemDep
) -> SkillRegistration:
    content = await file.read(MAX_SKILL_BYTES + 1)
    if len(content) > MAX_SKILL_BYTES:
        raise HTTPException(status_code=413, detail="Skill upload exceeds 32 MiB.")
    try:
        skill_id = await save_skills(system_id, file.filename or "", content)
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
async def download_archive(
    run_id: RunId, filename: ArchiveName, system_id: SystemDep
) -> FileResponse:
    return await archive_download(system_id, run_id, filename)


@router.get("/harness/input/{run_id}/{filename:path}", response_class=FileResponse)
async def download_input(
    run_id: RunId, filename: str, system_id: SystemDep
) -> FileResponse:
    return await input_download(system_id, run_id, filename)


@router.get("/harness/skills/{skill_id}", response_class=FileResponse)
async def download_skill(skill_id: UUID, system_id: SystemDep) -> FileResponse:
    return await skill_download(system_id, skill_id)
