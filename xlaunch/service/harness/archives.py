"""保存和查找 Harness 运行的输入附件与输出归档。"""

from contextlib import aclosing
from pathlib import Path, PureWindowsPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import BinaryIO
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from anyio import CancelScope
from anyio import Path as AsyncPath
from asyncer import asyncify
from opensandbox import Sandbox

from harness_worker.protocol import (
    WORKSPACE_DIR,
    ArchiveOutput,
    validate_workspace_path,
)
from xlaunch.setting import PathsConfig, load_paths_config

MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_INPUT_FILES = 128
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024


class InvalidInputUpload(ValueError):
    """上传文件名无效或重复。"""


def _save_inputs(root: Path, files: list[tuple[str, BinaryIO]]) -> str:
    names: set[str] = set()
    for name, _ in files:
        if (
            name in {"", ".", ".."}
            or len(name.encode("utf-8")) > 255
            or name.endswith((".", " "))
            or any(c in '/\\:*?"<>|' or ord(c) < 32 or ord(c) == 127 for c in name)
            or PureWindowsPath(name).is_reserved()
        ):
            raise InvalidInputUpload("Upload filenames must be valid plain filenames.")
        key = name.casefold()
        if key in names:
            raise InvalidInputUpload("Upload filenames must be unique.")
        names.add(key)

    run_id = uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as staging:
        run = Path(staging) / run_id
        directory = run / "input"
        directory.mkdir(parents=True)
        for name, source in files:
            with (directory / name).open("xb") as destination:
                copyfileobj(source, destination)
        run.rename(root / run_id)
    return run_id


async def save_inputs(system_id: str, files: list[tuple[str, BinaryIO]]) -> str:
    paths = await load_paths_config()
    return await asyncify(_save_inputs)(paths.archives / system_id, files)


def _find_inputs(
    paths: PathsConfig, system_id: str, run_id: str
) -> dict[str, Path] | None:
    directory = paths.archives.resolve() / system_id / run_id / "input"
    if directory.resolve() != directory or not directory.is_dir():
        return None
    return {
        validate_workspace_path(path.relative_to(directory).as_posix()): path
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.resolve() == path
    }


async def find_inputs(system_id: str, run_id: str) -> dict[str, Path] | None:
    paths = await load_paths_config()
    return await asyncify(_find_inputs)(paths, system_id, run_id)


async def save_output(
    sandbox: Sandbox, system_id: str, run_id: str, files: ArchiveOutput
) -> str:
    paths = await load_paths_config()
    directory = AsyncPath(paths.archives) / system_id / run_id / "output"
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
        # 同一个 run_id 可以再次运行。原子创建下载文件以保留已有输出。
        try:
            await target.hardlink_to(temporary)
        except FileExistsError:
            suffix = f"-{uuid4().hex}.zip"
            # 同时遵守归档名字符上限和文件系统的 UTF-8 字节上限。
            stem = target.stem[: 128 - len(suffix)]
            stem = stem.encode("utf-8")[: 255 - len(suffix)].decode("utf-8", "ignore")
            target = directory / f"{stem}{suffix}"
            await target.hardlink_to(temporary)
        return target.name
    finally:
        with CancelScope(shield=True):
            await temporary.unlink(missing_ok=True)


async def find_output(system_id: str, run_id: str, filename: str) -> AsyncPath | None:
    paths = await load_paths_config()
    root = (await AsyncPath(paths.archives).resolve()) / system_id
    for directory in (root / run_id / "output", root / run_id):
        path = directory / filename
        if await path.resolve() == path and await path.is_file():
            return path
    return None
