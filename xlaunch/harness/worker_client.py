"""执行沙箱内的 Worker 并转发标准输出中的事件。"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import timedelta
from json import dumps
from pathlib import Path
from urllib.parse import quote

from anyio import Path as AsyncPath
from anyio import fail_after
from loguru import logger
from opensandbox import Sandbox
from opensandbox.models.execd import ExecutionHandlers, OutputMessage, RunCommandOpts
from opensandbox.models.filesystem import WriteEntry
from pydantic import JsonValue

from harness_worker.protocol import (
    REQUEST_FILE,
    SKILLS_DIR,
    WORKSPACE_DIR,
    ArchiveOutput,
    WorkerEvent,
    WorkerRequest,
)
from xlaunch.harness.run_request import HarnessRequest
from xlaunch.settings import ModelConfig
from xlaunch.storage.run_files import save_output
from xlaunch.storage.skills import SkillBundle

RUN_TIMEOUT = timedelta(minutes=3)
MAX_WORKER_EVENT = 8 * 1024 * 1024
WORKER_DIR = "/opt/xlaunch"


class StructuredOutputRequired(RuntimeError):
    """Worker 结束前未提交符合要求的结构化数据。"""


class ArchiveRequired(RuntimeError):
    """Worker 结束前未保存请求指定的归档。"""


async def execute_worker(
    sandbox: Sandbox,
    request: HarnessRequest,
    model: ModelConfig,
    *,
    system_id: str,
    run_id: str,
    emit: Callable[[str, dict[str, JsonValue]], Awaitable[None]],
    skills: SkillBundle | None = None,
    inputs: dict[str, Path] | None = None,
) -> None:
    worker_request = WorkerRequest(
        prompt=request.prompt,
        files=request.files,
        archive_paths=request.archive_paths,
        schema=request.output_schema,
        mcp=request.mcp,
        attachments=list(inputs) if inputs else None,
    )
    if inputs:
        await sandbox.files.write_files(
            [
                WriteEntry(
                    path=f"{WORKSPACE_DIR}/{name}",
                    data=await AsyncPath(path).read_bytes(),
                    mode=664,
                    group="xlaunch-shell",
                )
                for name, path in inputs.items()
            ]
        )
    entries = [
        WriteEntry(
            path=REQUEST_FILE,
            data=worker_request.model_dump_json(by_alias=True, exclude_none=True),
            mode=600,
        )
    ]
    if skills is not None:
        entries.extend(
            WriteEntry(path=f"{SKILLS_DIR}/{path}", data=content, mode=644)
            for path, content in skills.items()
        )
    await sandbox.files.write_files(entries)
    fragments: list[str] = []
    pending_size = 0
    worker_done = False
    has_structured_output = False
    has_archive = False
    expected_paths = (
        sorted(request.archive_paths) if request.archive_paths is not None else None
    )

    async def read_output(name: str) -> AsyncGenerator[bytes, None]:
        return await sandbox.files.read_bytes_stream(f"{WORKSPACE_DIR}/{name}")

    async def stdout(output: OutputMessage) -> None:
        # Execd 可能把一条 JSON 拆成多块，也可能在一块里返回多条。
        nonlocal pending_size, worker_done, has_structured_output, has_archive
        lines = output.text.split("\n")
        for index, line in enumerate(lines):
            if line:
                pending_size += len(line)
                if pending_size > MAX_WORKER_EVENT:
                    raise RuntimeError("Oversized worker event")
                fragments.append(line)
            if index == len(lines) - 1 or not fragments:
                continue
            if worker_done:
                raise RuntimeError("Unexpected output after worker.done")
            event = WorkerEvent.model_validate_json("".join(fragments))
            fragments.clear()
            pending_size = 0
            if event.type == "worker.done":
                worker_done = True
            elif event.type == "output.archive":
                if expected_paths is None:
                    raise ValueError("The user has not requested any file artifacts.")
                files = ArchiveOutput.model_validate(event.data)
                if sorted(files.paths) != expected_paths:
                    raise ArchiveRequired
                name = await save_output(
                    system_id, run_id, files, read_file=read_output
                )
                has_archive = True
                await emit(
                    "archive.ready",
                    {
                        "filename": name,
                        "url": f"/api/harness/archives/{run_id}/{quote(name, safe='')}",
                    },
                )
            elif event.type == "output.structured":
                data = {
                    **event.data,
                    "data": dumps(event.data["data"], ensure_ascii=False),
                }
                has_structured_output = True
                await emit(event.type, data)
            else:
                await emit(event.type, event.data)

    async def stderr(_: OutputMessage) -> None:
        # Worker 诊断可能包含模型请求内容，服务日志只记录输出发生。
        logger.debug("Harness worker wrote to stderr (run_id={})", run_id)

    # 本地超时留出少量余量，让远端先终止命令并返回退出状态。
    with fail_after(RUN_TIMEOUT.total_seconds() + 5):
        execution = await sandbox.commands.run(
            [
                f"{WORKER_DIR}/.venv/bin/python",
                "-u",
                "-P",
                "-m",
                "harness_worker.worker",
            ],
            opts=RunCommandOpts(
                working_directory=WORKSPACE_DIR,
                timeout=RUN_TIMEOUT,
                envs={**model.worker_env(), "PYTHONPATH": WORKER_DIR},
            ),
            handlers=ExecutionHandlers(
                on_stdout=stdout, on_stderr=stderr, skip_accumulation=True
            ),
        )
    if execution.exit_code != 0 or fragments or not worker_done:
        raise RuntimeError(f"Worker did not complete (exit_code={execution.exit_code})")
    if request.output_schema is not None and not has_structured_output:
        raise StructuredOutputRequired
    if expected_paths is not None and not has_archive:
        raise ArchiveRequired
