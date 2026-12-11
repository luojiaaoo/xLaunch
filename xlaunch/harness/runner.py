"""管理一次 Harness 运行的沙箱生命周期和事件流。"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from traceback import format_exception

from anyio import CancelScope, create_memory_object_stream, fail_after
from asyncer import create_task_group
from loguru import logger
from opensandbox import Sandbox
from opensandbox.config import ConnectionConfig
from pydantic import JsonValue

from xlaunch.harness.package_install import INIT_TIMEOUT, install_dependencies
from xlaunch.harness.run_request import HarnessRequest
from xlaunch.harness.worker_client import (
    WORKER_SHUTDOWN_GRACE,
    OutputFilesRequired,
    StructuredOutputRequired,
    WorkerExecutionError,
    execute_worker,
)
from xlaunch.settings import Settings
from xlaunch.storage.skills import SkillBundle

# 服务传给路由的事件，由事件名和包含 run_id 的数据组成。
type RunEvent = tuple[str, dict[str, JsonValue]]


def _redact(text: str, request: HarnessRequest, settings: Settings) -> str:
    secrets = {
        settings.model.api_key.get_secret_value().strip(),
        settings.sandbox.api_key.get_secret_value(),
    }
    for server in (request.mcp or {}).values():
        secrets.update(server.headers.values())
    for secret in sorted(secrets - {""}, key=len, reverse=True):
        text = text.replace(secret, "[redacted]")
    return text


class HarnessRun:
    def __init__(
        self,
        run_id: str,
        record: Callable[[str, dict[str, JsonValue]], Awaitable[None]],
    ) -> None:
        self.id = run_id
        self._record = record
        # 客户端读取较慢时暂停接收更多事件，限制内存中的待发送队列。
        self._send_events, self._receive_events = create_memory_object_stream[RunEvent](
            32
        )

    @classmethod
    @asynccontextmanager
    async def start(
        cls,
        request: HarnessRequest,
        settings: Settings,
        *,
        system_id: str,
        run_id: str,
        record: Callable[[str, dict[str, JsonValue]], Awaitable[None]],
        skills: SkillBundle | None = None,
        inputs: dict[str, Path] | None = None,
    ) -> AsyncIterator["HarnessRun"]:
        """开始一次运行，退出时等待任务完成沙箱清理。"""
        run = cls(run_id, record)
        with run._receive_events:
            async with create_task_group() as tasks:
                tasks.soonify(run._run)(
                    request, settings, system_id, skills, inputs or {}
                )
                try:
                    yield run
                finally:
                    tasks.cancel_scope.cancel()

    async def events(self) -> AsyncIterator[RunEvent]:
        async for event in self._receive_events:
            yield event
            if event[0] in {"run.completed", "run.error"}:
                return

    async def _emit(self, event: str, data: dict[str, JsonValue] | None = None) -> None:
        payload = {"run_id": self.id, **(data or {})}
        await self._record(event, payload)
        await self._send_events.send((event, payload))

    async def _run(
        self,
        request: HarnessRequest,
        settings: Settings,
        system_id: str,
        skills: SkillBundle | None,
        inputs: dict[str, Path],
    ) -> None:
        with self._send_events:
            try:
                await self._emit("run.started")
                await self._run_in_sandbox(request, settings, system_id, skills, inputs)
                await self._emit("run.completed")
            except WorkerExecutionError as exc:
                failure = (exc.code, str(exc), exc.stderr)
            except StructuredOutputRequired as exc:
                failure = ("structured_output_required", str(exc), "")
            except OutputFilesRequired as exc:
                failure = ("output_files_required", str(exc), "")
            except Exception as exc:  # noqa: BLE001 - 报告未预期的运行失败。
                self._log_api_error("Harness run failed", exc, request, settings)
                reason = str(exc).strip()
                failure = (
                    "run_failed",
                    f"{type(exc).__name__}: {reason}" if reason else type(exc).__name__,
                    "",
                )
            else:
                return

            code, reason, stderr = failure
            payload = {
                "run_id": self.id,
                "code": code,
                "reason": _redact(reason, request, settings)[:4096],
                "traceback": _redact(stderr, request, settings),
            }
            try:
                await self._record("run.error", payload)
            except Exception as exc:  # noqa: BLE001 - 数据库不可用时仍向客户端发送失败原因。
                self._log_api_error(
                    "Failed to record run error", exc, request, settings
                )
            await self._send_events.send(("run.error", payload))

    def _log_api_error(
        self,
        message: str,
        exc: Exception,
        request: HarnessRequest,
        settings: Settings,
    ) -> None:
        logger.error(
            "{} (run_id={}, request_id={})\n{}",
            message,
            self.id,
            getattr(exc, "request_id", None),
            _redact("".join(format_exception(exc)).rstrip(), request, settings),
        )

    async def _run_in_sandbox(
        self,
        request: HarnessRequest,
        settings: Settings,
        system_id: str,
        skills: SkillBundle | None,
        inputs: dict[str, Path],
    ) -> None:
        sandbox = None
        # 额外 180 秒覆盖就绪、文件传输、命令退出回报和清理。
        ttl = timedelta(
            minutes=request.timeout_minutes, seconds=180
        ) + WORKER_SHUTDOWN_GRACE
        if request.init is not None:
            ttl += INIT_TIMEOUT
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
                    timeout=ttl,
                    ready_timeout=timedelta(seconds=90),
                    resource={"cpu": "1", "memory": "512Mi"},
                    metadata={"app": "xlaunch", "run-id": self.id},
                )
            await self._emit("sandbox.ready")
            if request.init is not None:
                await install_dependencies(sandbox, request.init, emit=self._emit)
            await execute_worker(
                sandbox,
                request,
                settings.model,
                system_id=system_id,
                run_id=self.id,
                emit=self._emit,
                skills=skills,
                inputs=inputs,
            )
        finally:
            if sandbox is not None:
                try:
                    # 断连取消运行任务后，仍给远端清理留出有限的时间。
                    with fail_after(15, shield=True):
                        await sandbox.destroy()
                except Exception as exc:  # noqa: BLE001 - 优先保留原始运行错误。
                    self._log_api_error(
                        f"Sandbox cleanup failed (sandbox_id={sandbox.id})",
                        exc,
                        request,
                        settings,
                    )
