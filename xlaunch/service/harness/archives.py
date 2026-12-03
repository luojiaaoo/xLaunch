"""从沙箱读取工作区文件，在 API 容器内打包并保存归档。"""

from contextlib import aclosing
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from anyio import CancelScope, Path
from asyncer import asyncify
from opensandbox import Sandbox

from harness_worker.protocol import WORKSPACE_DIR, ArchiveOutput
from xlaunch.setting import load_paths_config

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024


async def save_archive(sandbox: Sandbox, run_id: str, files: ArchiveOutput) -> None:
    paths = await load_paths_config()
    directory = Path(paths.archives) / run_id
    await directory.mkdir(parents=True, exist_ok=True)
    target = directory / files.filename
    temporary = directory / f".{uuid4().hex}.part"
    size = 0
    try:
        with ZipFile(str(temporary), "x", compression=ZIP_DEFLATED) as archive:
            for name in dict.fromkeys(files.paths):
                async with aclosing(
                    await sandbox.files.read_bytes_stream(f"{WORKSPACE_DIR}/{name}")
                ) as chunks:
                    with archive.open(name, "w") as member:
                        write = asyncify(member.write)
                        async for chunk in chunks:
                            size += len(chunk)
                            if size > MAX_ARCHIVE_BYTES:
                                raise RuntimeError("Archive input exceeds 32 MiB.")
                            await write(chunk)
        if (await temporary.stat()).st_size > MAX_ARCHIVE_BYTES:
            raise RuntimeError("ZIP archive exceeds 32 MiB.")
        if await target.exists():
            raise FileExistsError(files.filename)
        await temporary.replace(target)
    finally:
        with CancelScope(shield=True):
            await temporary.unlink(missing_ok=True)


async def find_archive(run_id: str, filename: str) -> Path | None:
    paths = await load_paths_config()
    root = await Path(paths.archives).resolve()
    path = root / run_id / filename
    if await path.resolve() == path and await path.is_file():
        return path
    return None
