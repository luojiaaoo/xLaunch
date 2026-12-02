"""管理一次 Harness 运行的沙箱生命周期和事件流。"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from json import JSONDecodeError, JSONDecoder
from uuid import uuid4

from anyio import CancelScope, create_memory_object_stream, fail_after
from asyncer import create_task_group
from opensandbox import Sandbox
from opensandbox.config import ConnectionConfig
from opensandbox.models.execd import ExecutionHandlers, OutputMessage, RunCommandOpts
from opensandbox.models.filesystem import WriteEntry

from xlaunch.schema.api import HarnessRequest
from xlaunch.schema.harness import REQUEST_FILE, RunEvent, WorkerEvent
from xlaunch.setting import Settings

logger = logging.getLogger(__name__)
RUN_TIMEOUT = timedelta(minutes=3)
MAX_WORKER_EVENT = 256_000


class HarnessRun:
    def __init__(self) -> None:
        self.id = uuid4().hex
        # 客户端读取较慢时暂停接收更多事件，限制内存中的待发送队列。
        self._send_events, self._receive_events = create_memory_object_stream[RunEvent](
            32
        )

    @classmethod
    @asynccontextmanager
    async def start(
        cls, request: HarnessRequest, settings: Settings
    ) -> AsyncIterator["HarnessRun"]:
        """开始一次运行，退出时等待任务完成沙箱清理。"""
        run = cls()
        with run._send_events, run._receive_events:
            async with create_task_group() as tasks:
                tasks.soonify(run._run)(request, settings)
                try:
                    yield run
                finally:
                    tasks.cancel_scope.cancel()

    async def events(self) -> AsyncIterator[RunEvent]:
        async for event in self._receive_events:
            yield event
            if event[0] in {"run.completed", "run.error"}:
                return

    async def _emit(self, event: str, **data: str | bool) -> None:
        await self._send_events.send((event, {"run_id": self.id, **data}))

    async def _execute(
        self, sandbox: Sandbox, request: HarnessRequest, settings: Settings
    ) -> None:
        await sandbox.files.write_files(
            [WriteEntry(path=REQUEST_FILE, data=request.model_dump_json(), mode=600)]
        )
        decoder = JSONDecoder()
        pending = ""
        worker_done = False

        async def stdout(output: OutputMessage) -> None:
            # Execd 可能把一条 JSON 拆成多块，也可能在一块里返回多条。
            nonlocal pending, worker_done
            pending = (pending + output.text).lstrip()
            while pending:
                try:
                    record, end = decoder.raw_decode(pending)
                except JSONDecodeError:
                    if len(pending) > MAX_WORKER_EVENT:
                        raise RuntimeError("Oversized or invalid worker output")
                    break
                if end > MAX_WORKER_EVENT or worker_done:
                    raise RuntimeError("Invalid worker event sequence")
                pending = pending[end:].lstrip()
                event = WorkerEvent.model_validate(record)
                if event.type == "worker.done":
                    worker_done = True
                else:
                    await self._emit(event.type, **event.data)

        async def stderr(_: OutputMessage) -> None:
            # Worker 诊断可能包含模型请求内容，服务日志只记录输出发生。
            logger.debug("Harness worker wrote to stderr (run_id=%s)", self.id)

        # 本地超时留出少量余量，让远端先终止命令并返回退出状态。
        with fail_after(RUN_TIMEOUT.total_seconds() + 5):
            execution = await sandbox.commands.run(
                [
                    "/opt/xlaunch/.venv/bin/python",
                    "-u",
                    "-m",
                    "xlaunch.harness_worker.worker",
                ],
                opts=RunCommandOpts(
                    working_directory="/opt/xlaunch",
                    timeout=RUN_TIMEOUT,
                    envs=settings.model.worker_env(),
                ),
                handlers=ExecutionHandlers(
                    on_stdout=stdout, on_stderr=stderr, skip_accumulation=True
                ),
            )
        if execution.exit_code != 0 or pending or not worker_done:
            raise RuntimeError(
                f"Worker did not complete (exit_code={execution.exit_code})"
            )

    async def _run(self, request: HarnessRequest, settings: Settings) -> None:
        await self._emit("run.started")
        sandbox = None
        error = None
        stage = "sandbox_start_failed"
        try:
            # 创建期间遇到断连时，等待 SDK 返回沙箱实例或完成失败清理。
            with CancelScope(shield=True):
                sandbox = await Sandbox.create(
                    settings.sandbox.image,
                    connection_config=ConnectionConfig(
                        domain=settings.sandbox.domain,
                        protocol=settings.sandbox.protocol,
                        api_key=settings.sandbox.api_key.get_secret_value(),
                        use_server_proxy=True,
                        request_timeout=timedelta(seconds=60),
                    ),
                    timeout=timedelta(minutes=6),
                    ready_timeout=timedelta(seconds=90),
                    resource={"cpu": "1", "memory": "512Mi"},
                    metadata={"app": "xlaunch", "run-id": self.id},
                )
            await self._emit("sandbox.ready")
            stage = "worker_failed"
            await self._execute(sandbox, request, settings)
        except Exception as exc:  # noqa: BLE001 - 将运行失败作为事件发给客户端。
            error = stage
            logger.warning(
                "Harness run failed (run_id=%s, stage=%s, exception=%s, request_id=%s)",
                self.id,
                stage,
                type(exc).__name__,
                getattr(exc, "request_id", None),
            )
        finally:
            if sandbox is not None:
                try:
                    # 断连取消运行任务后，仍给远端清理留出有限的时间。
                    with fail_after(15, shield=True):
                        await sandbox.destroy()
                except Exception as exc:  # noqa: BLE001 - 优先保留原始运行错误。
                    error = error or "sandbox_cleanup_failed"
                    logger.warning(
                        "Sandbox cleanup failed (run_id=%s, sandbox_id=%s, exception=%s)",
                        self.id,
                        sandbox.id,
                        type(exc).__name__,
                    )

        # 请求远端清理后再发送终态，清理失败也会通过事件报告。
        if error is not None:
            await self._emit("run.error", code=error)
        else:
            await self._emit("run.completed")
