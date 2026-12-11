"""执行沙箱内的 Worker 并转发标准输出中的事件。"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import timedelta
from json import dumps
from pathlib import Path
from time import time
from urllib.parse import quote

from anyio import Path as AsyncPath
from anyio import fail_after
from opensandbox import Sandbox
from opensandbox.models.execd import ExecutionHandlers, OutputMessage, RunCommandOpts
from opensandbox.models.filesystem import WriteEntry
from pydantic import JsonValue

from harness_worker.protocol import (
    REQUEST_FILE,
    SKILLS_DIR,
    WORKSPACE_DIR,
    OutputFile,
    WorkerEvent,
    WorkerModelError,
    WorkerRequest,
)
from xlaunch.harness.run_request import HarnessRequest
from xlaunch.settings import ModelConfig
from xlaunch.storage.run_files import MAX_OUTPUT_BYTES, save_output
from xlaunch.storage.skills import SkillBundle

MAX_WORKER_EVENT = 8 * 1024 * 1024
MAX_WORKER_STDERR = 16_384
WORKER_SHUTDOWN_GRACE = timedelta(minutes=5)
WORKER_EXIT_REPORT_GRACE_SECONDS = 5
WORKER_DIR = "/opt/xlaunch"


class WorkerExecutionError(RuntimeError):
    def __init__(
        self, reason: str, stderr: str = "", *, code: str = "worker_failed"
    ) -> None:
        super().__init__(reason)
        self.stderr = stderr
        self.code = code


class StructuredOutputRequired(RuntimeError):
    """Worker 结束前未提交符合要求的结构化数据。"""


class OutputFilesRequired(RuntimeError):
    """Worker 结束前未保存请求指定的输出文件。"""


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
        output_files=request.output_files,
        schema_properties=request.schema_properties,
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
    stderr_tail = ""
    pending_size = 0
    worker_finished: WorkerEvent | None = None
    model_error: WorkerModelError | None = None
    has_structured_output = False
    remaining_files = set(request.output_files or ())
    output_bytes = 0

    async def read_output(name: str) -> AsyncGenerator[bytes, None]:
        return await sandbox.files.read_bytes_stream(f"{WORKSPACE_DIR}/{name}")

    async def stdout(output: OutputMessage) -> None:
        # Execd 可能把一条 JSON 拆成多块，也可能在一块里返回多条。
        nonlocal \
            pending_size, \
            worker_finished, \
            model_error, \
            has_structured_output, \
            output_bytes
        lines = output.text.split("\n")
        for index, line in enumerate(lines):
            if line:
                pending_size += len(line)
                if pending_size > MAX_WORKER_EVENT:
                    raise RuntimeError("Oversized worker event")
                fragments.append(line)
            if index == len(lines) - 1 or not fragments:
                continue
            if worker_finished is not None or model_error is not None:
                raise RuntimeError("Unexpected output after worker terminal event.")
            event = WorkerEvent.model_validate_json("".join(fragments))
            fragments.clear()
            pending_size = 0
            if event.type in {"worker.done", "worker.abandoned", "worker.interrupted"}:
                worker_finished = event
            elif event.type == "worker.model_error":
                model_error = WorkerModelError.model_validate(event.data)
            elif event.type == "output.file":
                path = OutputFile.model_validate(event.data).path
                if path not in remaining_files:
                    raise ValueError("Unexpected or repeated output file.")
                size = await save_output(
                    system_id,
                    run_id,
                    path,
                    max_bytes=MAX_OUTPUT_BYTES - output_bytes,
                    read_file=read_output,
                )
                output_bytes += size
                remaining_files.remove(path)
                await emit(
                    event.type,
                    {
                        "path": path,
                        "url": f"/api/harness/output/{run_id}/{quote(path)}",
                    },
                )
            elif event.type == "output.structured":
                if request.schema_properties is None:
                    raise ValueError("Unexpected structured output.")
                data = {
                    **event.data,
                    "data": dumps(event.data["data"], ensure_ascii=False),
                }
                has_structured_output = True
                await emit(event.type, data)
            else:
                await emit(event.type, event.data)

    async def stderr(output: OutputMessage) -> None:
        nonlocal stderr_tail
        # Python 的异常类型和消息通常在堆栈末尾。
        stderr_tail = (stderr_tail + output.text[-MAX_WORKER_STDERR:])[
            -MAX_WORKER_STDERR:
        ]

    worker_budget = timedelta(minutes=request.timeout_minutes)
    command_timeout = worker_budget + WORKER_SHUTDOWN_GRACE
    try:
        with fail_after(
            command_timeout.total_seconds() + WORKER_EXIT_REPORT_GRACE_SECONDS
        ) as api_timeout:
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
                    timeout=command_timeout,
                    envs={
                        **model.worker_env(),
                        "PYTHONPATH": WORKER_DIR,
                        "PYTHONIOENCODING": "utf-8",
                        "XLAUNCH_WORKER_DEADLINE": str(
                            time() + worker_budget.total_seconds()
                        ),
                    },
                ),
                handlers=ExecutionHandlers(
                    on_stdout=stdout, on_stderr=stderr, skip_accumulation=True
                ),
            )
    except TimeoutError as exc:
        if not api_timeout.cancelled_caught:
            raise
        raise WorkerExecutionError(
            "Worker did not report an exit before the API deadline.",
            stderr_tail.strip(),
            code="worker_timeout",
        ) from exc
    if model_error is not None and not fragments:
        raise WorkerExecutionError(model_error.reason, code="model_failed")
    if execution.error is not None and execution.error.name == "CommandTimeout":
        raise WorkerExecutionError(
            "Worker command timed out in the sandbox.",
            stderr_tail.strip(),
            code="worker_timeout",
        )
    if execution.error is not None or execution.exit_code != 0:
        reason = f"Worker command failed (exit_code={execution.exit_code})"
        if execution.error is not None:
            reason = f"{reason}: {execution.error.name}: {execution.error.value}"
        raise WorkerExecutionError(reason, stderr_tail.strip())
    if fragments:
        raise WorkerExecutionError(
            "Worker ended with an incomplete event.", stderr_tail.strip()
        )
    if worker_finished is None:
        raise WorkerExecutionError(
            "Worker exited without sending a terminal event.", stderr_tail.strip()
        )
    if worker_finished.type == "worker.abandoned":
        reason = worker_finished.data.get("reason")
        raise WorkerExecutionError(
            reason
            if isinstance(reason, str) and reason
            else "Agent gave up and ended the run.",
            code="agent_abandoned",
        )
    if worker_finished.type == "worker.interrupted":
        reason = worker_finished.data.get("reason")
        raise WorkerExecutionError(
            reason
            if isinstance(reason, str) and reason
            else "The run was interrupted with deliverables still pending.",
            code="worker_interrupted",
        )
    if request.schema_properties is not None and not has_structured_output:
        raise StructuredOutputRequired("Worker did not submit valid structured output.")
    if remaining_files:
        raise OutputFilesRequired("Worker did not submit all requested output files.")
