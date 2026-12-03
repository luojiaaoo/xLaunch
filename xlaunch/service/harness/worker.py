"""执行沙箱内的 Worker 并转发标准输出中的事件。"""

from collections.abc import Awaitable, Callable
from datetime import timedelta

from anyio import fail_after
from loguru import logger
from opensandbox import Sandbox
from opensandbox.models.execd import ExecutionHandlers, OutputMessage, RunCommandOpts
from opensandbox.models.filesystem import WriteEntry
from pydantic import JsonValue

from xlaunch.schema.api import HarnessRequest
from xlaunch.schema.harness import REQUEST_FILE, WORKSPACE_DIR, WorkerEvent
from xlaunch.setting import ModelConfig

RUN_TIMEOUT = timedelta(minutes=3)
MAX_WORKER_EVENT = 8 * 1024 * 1024
WORKER_DIR = "/opt/xlaunch"


async def execute_worker(
    sandbox: Sandbox,
    request: HarnessRequest,
    model: ModelConfig,
    *,
    run_id: str,
    emit: Callable[[str, dict[str, JsonValue]], Awaitable[None]],
) -> None:
    await sandbox.files.write_files(
        [
            WriteEntry(
                path=REQUEST_FILE,
                data=request.model_dump_json(exclude={"init"}),
                mode=600,
            )
        ]
    )
    fragments: list[str] = []
    pending_size = 0
    worker_done = False

    async def stdout(output: OutputMessage) -> None:
        # Execd 可能把一条 JSON 拆成多块，也可能在一块里返回多条。
        nonlocal pending_size, worker_done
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
                "xlaunch.harness_worker.worker",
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
