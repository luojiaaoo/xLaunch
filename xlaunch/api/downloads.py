"""解析已经完成归属校验的系统文件下载。"""

from uuid import UUID

from asyncer import asyncify
from fastapi import HTTPException, Response
from fastapi.responses import FileResponse

from xlaunch.storage.run_files import find_inputs, find_output
from xlaunch.storage.skills import build_skill_zip, find_skill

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


async def output_download(system_id: str, run_id: str, filename: str) -> FileResponse:
    path = await find_output(system_id, run_id, filename)
    if path is None:
        raise HTTPException(status_code=404, detail="Output file not found")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=path.name,
        headers=DOWNLOAD_HEADERS,
    )


async def skill_download(system_id: str, skill_id: UUID) -> Response:
    directory = await find_skill(system_id, skill_id)
    if directory is None:
        raise HTTPException(status_code=404, detail="Skill files not found")
    return Response(
        await asyncify(build_skill_zip)(directory),
        media_type="application/zip",
        headers={
            **DOWNLOAD_HEADERS,
            "Content-Disposition": f'attachment; filename="{skill_id}.zip"',
        },
    )
