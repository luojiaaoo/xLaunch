"""保存和查找 Harness 运行的输入附件与输出文件。"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import BinaryIO
from uuid import uuid4

from anyio import Path as AsyncPath
from asyncer import asyncify

from harness_worker.protocol import validate_workspace_path
from xlaunch.settings import PathsConfig, load_paths_config

MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_INPUT_FILES = 128
MAX_OUTPUT_BYTES = 32 * 1024 * 1024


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
    system_id: str,
    run_id: str,
    filename: str,
    *,
    max_bytes: int,
    read_file: Callable[[str], Awaitable[AsyncGenerator[bytes, None]]],
) -> tuple[str, int]:
    paths = await load_paths_config()
    directory = AsyncPath(paths.archives) / system_id / run_id / "output" / "files"
    await directory.mkdir(parents=True, exist_ok=True)
    output_id = uuid4().hex
    size = 0
    with TemporaryDirectory(dir=directory) as staging:
        pending = AsyncPath(staging) / output_id
        await pending.mkdir()
        # 工作区路径保留在下载地址中，宿主机文件名使用固定长度的摘要。
        destination = pending / sha256(filename.encode()).hexdigest()
        async with (
            await destination.open("xb") as target,
            aclosing(await read_file(filename)) as chunks,
        ):
            async for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise RuntimeError("Output files exceed 32 MiB.")
                await target.write(chunk)
        await pending.rename(directory / output_id)
    return f"{output_id}/{filename}", size


async def find_output(system_id: str, run_id: str, reference: str) -> AsyncPath | None:
    paths = await load_paths_config()
    root = (await AsyncPath(paths.archives).resolve()) / system_id
    output_id, filename = reference.split("/", 1)
    path = (
        root
        / run_id
        / "output"
        / "files"
        / output_id
        / sha256(filename.encode()).hexdigest()
    )
    if await path.resolve() == path and await path.is_file():
        return path
    return None
