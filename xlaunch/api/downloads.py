"""解析已经完成归属校验的系统文件下载。"""

from pathlib import PurePosixPath
from uuid import UUID
from zipfile import is_zipfile

from asyncer import asyncify
from fastapi import HTTPException
from fastapi.responses import FileResponse

from xlaunch.storage.run_files import find_inputs, find_output
from xlaunch.storage.skills import find_skill

DOWNLOAD_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
}


async def input_download(system_id: str, run_id: str, filename: str) -> FileResponse:
    files = await find_inputs(system_id, run_id)
    if files is None or filename not in files:
        raise HTTPException(status_code=404, detail="Input file not found")
    return FileResponse(
        files[filename],
        media_type="application/octet-stream",
        filename=files[filename].name,
        headers=DOWNLOAD_HEADERS,
    )


async def output_download(system_id: str, run_id: str, reference: str) -> FileResponse:
    path = await find_output(system_id, run_id, reference)
    if path is None:
        raise HTTPException(status_code=404, detail="Output file not found")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=PurePosixPath(reference).name,
        headers=DOWNLOAD_HEADERS,
    )


async def skill_download(system_id: str, skill_id: UUID) -> FileResponse:
    path = await find_skill(system_id, skill_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Skill files not found")
    if await asyncify(is_zipfile)(str(path)):
        name, media_type = "skills.zip", "application/zip"
    else:
        async with await path.open("rb") as source:
            prefix = await source.read(4096)
        if prefix.lstrip().startswith(b"{"):
            name, media_type = "skills.json", "application/json"
        else:
            name, media_type = "SKILL.md", "text/markdown"
    return FileResponse(
        path, media_type=media_type, filename=name, headers=DOWNLOAD_HEADERS
    )
