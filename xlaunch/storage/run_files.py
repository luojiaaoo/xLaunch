"""保存和查找 Harness 运行的输入附件与输出文件。"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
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


def is_archive_filename(name: str) -> bool:
    return (
        name not in {"", ".", ".."}
        and len(name.encode("utf-8")) <= 255
        and not name.endswith((".", " "))
        and not any(c in '/\\:*?"<>|' or ord(c) < 32 or ord(c) == 127 for c in name)
        and not PureWindowsPath(name).is_reserved()
    )


def _save_inputs(root: Path, files: list[tuple[str, BinaryIO]]) -> str:
    names: set[str] = set()
    for name, _ in files:
        if not is_archive_filename(name):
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


async def _run_archive(system_id: str, run_id: str) -> AsyncPath:
    paths = await load_paths_config()
    return (await AsyncPath(paths.archives).resolve()) / system_id / run_id


async def _output_path(root: AsyncPath, filename: str) -> AsyncPath | None:
    if len(filename) > 256 or not all(
        is_archive_filename(part) for part in filename.split("/")
    ):
        return None
    path = root / "output" / filename
    return path if await path.resolve() == path else None


async def save_output(
    system_id: str,
    run_id: str,
    filename: str,
    *,
    max_bytes: int,
    read_file: Callable[[str], Awaitable[AsyncGenerator[bytes, None]]],
) -> int:
    root = await _run_archive(system_id, run_id)
    path = await _output_path(root, filename)
    if path is None:
        raise ValueError("Invalid output archive path.")
    await path.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with TemporaryDirectory(dir=root) as staging:
        pending = AsyncPath(staging) / "file"
        async with (
            await pending.open("xb") as target,
            aclosing(await read_file(filename)) as chunks,
        ):
            async for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise RuntimeError("Output files exceed 32 MiB.")
                await target.write(chunk)
        await pending.replace(path)
    return size


async def find_output(system_id: str, run_id: str, filename: str) -> AsyncPath | None:
    root = await _run_archive(system_id, run_id)
    path = await _output_path(root, filename)
    if path is not None and await path.is_file():
        return path
    return None
