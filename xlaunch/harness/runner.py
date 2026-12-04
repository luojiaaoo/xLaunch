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

from xlaunch.harness.package_install import install_dependencies
from xlaunch.harness.run_request import HarnessRequest
from xlaunch.harness.worker_client import (
    OutputFilesRequired,
    StructuredOutputRequired,
    WorkerExecutionError,
    execute_worker,
)
from xlaunch.settings import Settings
from xlaunch.storage.skills import SkillBundle

# 服务传给路由的事件，由事件名和包含 run_id 的数据组成。
type RunEvent = tuple[str, dict[str, JsonValue]]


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
        with run._send_events, run._receive_events:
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
        await self._emit("run.started")
        sandbox = None
        failure: tuple[str, Exception] | None = None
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
                    timeout=timedelta(minutes=10 if request.init else 6),
                    ready_timeout=timedelta(seconds=90),
                    resource={"cpu": "1", "memory": "512Mi"},
                    metadata={"app": "xlaunch", "run-id": self.id},
                )
            await self._emit("sandbox.ready")
            if request.init is not None:
                stage = "dependencies_failed"
                await install_dependencies(sandbox, request.init, emit=self._emit)
            stage = "worker_failed"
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
        except StructuredOutputRequired as exc:
            failure = ("structured_output_required", exc)
        except OutputFilesRequired as exc:
            failure = ("output_files_required", exc)
        except Exception as exc:  # noqa: BLE001 - 将运行失败作为事件发给客户端。
            failure = (stage, exc)
            logger.warning(
                "Harness run failed (run_id={}, stage={}, exception={}, request_id={})",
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
                    if failure is None:
                        failure = ("sandbox_cleanup_failed", exc)
                    logger.warning(
                        "Sandbox cleanup failed (run_id={}, sandbox_id={}, exception={})",
                        self.id,
                        sandbox.id,
                        type(exc).__name__,
                    )

        # 请求远端清理后再发送终态，清理失败也会通过事件报告。
        if failure is not None:
            code, exc = failure
            reason = str(exc).strip() or type(exc).__name__
            stack = exc.stderr if isinstance(exc, WorkerExecutionError) else ""
            if not stack:
                stack = "".join(format_exception(exc)).rstrip()
            secrets = {
                settings.model.api_key.get_secret_value().strip(),
                settings.sandbox.api_key.get_secret_value(),
            }
            for server in (request.mcp or {}).values():
                secrets.update(server.headers.values())
            for secret in sorted(secrets - {""}, key=len, reverse=True):
                reason = reason.replace(secret, "[redacted]")
                stack = stack.replace(secret, "[redacted]")
            await self._emit(
                "run.error", {"code": code, "reason": reason, "traceback": stack}
            )
        else:
            await self._emit("run.completed")
