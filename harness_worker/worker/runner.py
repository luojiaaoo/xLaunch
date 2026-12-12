"""在沙箱内运行 Agent，直至交付完成、主动放弃或被强制打断。"""

import os
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from json import dumps
from math import ceil
from pathlib import Path as SyncPath
from time import monotonic, time
from typing import Any

from agent_framework import (
    AgentSession,
    ChatContext,
    ContextProvider,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    Message,
    MiddlewareTermination,
    SessionContext,
    SkillsProvider,
    TodoProvider,
    chat_middleware,
    create_harness_agent,
    function_middleware,
    merge_chat_options,
)
from agent_framework.exceptions import ChatClientException
from anyio import Path

from harness_worker.context_budget import (
    ContextBudgetError,
    create_automatic_compaction,
)
from harness_worker.protocol import (
    REQUEST_FILE,
    SKILLS_DIR,
    WORKSPACE_DIR,
    WorkerEvent,
    WorkerRequest,
)
from harness_worker.tools.control import RunControl
from harness_worker.tools.mcp import connect_mcp_tool
from harness_worker.tools.shell import shell_tool

from .deliverables import Deliverables
from .events import ModelBlocks, emit, stream_tool_invocation
from .helper import finish_tool_loop
from .model import (
    ModelResponseError,
    create_model_client,
    describe_model_request_error,
)

TIMEOUT_NOTICE_SECONDS = 30
INTERRUPTION_RESERVE_SECONDS = 10
MAX_FINAL_SUMMARY_TURNS = 3
INTERRUPTION_SUMMARY_INSTRUCTIONS = (
    "Immediately reply in plain text in the original user's language. "
    "Use two short sections: why the run could not be completed and which "
    "requested deliverables remain unfinished. Report only known facts."
)


async def run(request: WorkerRequest, workspace: Path) -> None:
    deadline_timestamp = float(os.environ["XLAUNCH_WORKER_DEADLINE"])
    deadline = monotonic() + (deadline_timestamp - time())
    interrupt_at = deadline - INTERRUPTION_RESERVE_SECONDS
    store = FileSystemAgentFileStore(workspace)
    prompt = request.prompt
    if request.attachments:
        prompt += (
            "\n\nThe user uploaded the following attachments. They are already in "
            "the working directory at these relative paths. Use them as input for the task.\n"
            + dumps(request.attachments, ensure_ascii=False)
        )
    deliverables = Deliverables(request, SyncPath(workspace))
    prompt += deliverables.prompt_suffix

    def should_interrupt() -> bool:
        return bool(deliverables.pending) and monotonic() >= interrupt_at

    shell = shell_tool(SyncPath(workspace))
    todos = TodoProvider()

    async def describe_remaining_work(session: AgentSession) -> list[str]:
        items = await todos.store.load_items(session, source_id=todos.source_id)
        pending_todos = [
            f"Todo #{item.id}: {item.title}"
            + (f" ({item.description})" if item.description else "")
            for item in items
            if not item.is_complete
        ]
        return [*deliverables.pending.values(), *pending_todos]

    control = RunControl()
    private_tools = {tool.name for tool in [*deliverables.tools, control.give_up]}
    skills_provider = None
    skill_instructions = ""
    if await Path(SKILLS_DIR).is_dir():
        skills_provider = SkillsProvider.from_paths(
            SKILLS_DIR,
            disable_load_skill_approval=True,
            disable_read_skill_resource_approval=True,
            script_extensions=(),
        )
        skill_instructions = (
            f"\n\nSkill files are under {SKILLS_DIR}/<skill-name>. "
            "Use run_shell with absolute paths to access skill files outside the workspace."
        )

    model_blocks = ModelBlocks()
    final_summary_turns = 0

    @chat_middleware
    async def guide_model_turn(
        context: ChatContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        nonlocal final_summary_turns
        if final_summary_turns >= MAX_FINAL_SUMMARY_TURNS:
            # 首次总结后，工具调用被拒时最多再请求两次总结。
            finish_tool_loop(
                context, content="模型在总结阶段反复请求已禁用的工具，未能完成总结。"
            )
            return

        remaining = deadline - monotonic()
        if not deliverables.pending:
            notice = (
                "All requested deliverables have been submitted. All tools are disabled. "
                "Reply directly with the steps you took in order."
            )
        elif control.interrupted or remaining <= INTERRUPTION_RESERVE_SECONDS:
            if not control.interrupted:
                model_blocks.flush()
                model_blocks.last_content = ""
            control.interrupted = True
            notice = (
                "The run was forcibly interrupted because its tool execution budget ended. "
                "All tools are disabled. "
                + INTERRUPTION_SUMMARY_INSTRUCTIONS
            )
        elif remaining <= TIMEOUT_NOTICE_SECONDS:
            seconds = max(0, ceil(remaining - INTERRUPTION_RESERVE_SECONDS))
            notice = (
                f"Time limit approaching. You have about {seconds} seconds left to finish. "
                "Finish and submit the outstanding deliverables now."
            )
        else:
            await call_next()
            return

        options = merge_chat_options(
            dict(context.options or {}), {"instructions": notice}
        )
        if not deliverables.pending or control.interrupted:
            final_summary_turns += 1
            # 只修改本轮模型请求，保留函数中间件拒绝并记录异常工具调用的能力。
            options.update(tools=[], tool_choice="none")
        context.options = options

        if deliverables.pending:
            remaining_work = await describe_remaining_work(session)
            worklist = dumps(remaining_work, ensure_ascii=False)
            # 待办和路径可能来自用户输入，以临时 user 消息发给模型。
            reminder = Message(
                role="user", contents=[f"Current unfinished work:\n{worklist}"]
            )
            reminder_context = SessionContext(
                session_id=session.session_id, input_messages=[]
            )
            reminder_context.extend_messages("xlaunch-reminder", [reminder])
            context.messages = [*context.messages, *reminder_context.get_messages()]
        await call_next()

    class TurnGuidanceProvider(ContextProvider):
        async def before_run(self, *, context: SessionContext, **_: Any) -> None:
            # Provider 的中间件在每轮历史和工具组装后、上下文压缩前执行。
            context.extend_middleware(self.source_id, guide_model_turn)

    @function_middleware
    async def guard_tool_invocation(
        context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        model_blocks.flush()
        if control.abandonment_reason is not None:
            raise MiddlewareTermination("Goal abandoned.")
        name = context.function.name
        is_private = name in private_tools or name.startswith("todos_")
        blocked_result = None
        if not deliverables.pending:
            blocked_result = (
                "All requested deliverables have been submitted. Give the final reply now."
            )
        elif control.interrupted:
            blocked_result = (
                "Tools are disabled during the interruption summary. "
                + INTERRUPTION_SUMMARY_INSTRUCTIONS
            )
        if blocked_result is not None:
            context.result = blocked_result
            if not is_private:
                await stream_tool_invocation(
                    context, call_next, blocked_reason=blocked_result
                )
            return
        if is_private:
            await call_next()
            if name == control.give_up.name and control.abandonment_reason is not None:
                raise MiddlewareTermination("Goal abandoned.")
            return
        await stream_tool_invocation(context, call_next)

    max_output_tokens = int(os.environ["XLAUNCH_MAX_OUTPUT_TOKENS"])
    async with AsyncExitStack() as connections:
        client = create_model_client()
        connections.push_async_callback(client.close)
        automatic_compaction = create_automatic_compaction(
            context_tokens=int(os.environ["XLAUNCH_MAX_CONTEXT_WINDOW_TOKENS"]),
            output_tokens=max_output_tokens,
            summarizer=client,
        )
        mcp_tools = [
            await connect_mcp_tool(connections, name, config)
            for name, config in (request.mcp or {}).items()
        ]
        agent = create_harness_agent(
            client,
            name="xLaunch",
            agent_instructions=(
                "Complete the user's task. Use the workspace tools to inspect and edit "
                "files and run_shell to execute Bash commands. Workspace paths are relative. "
                "\n\nSubmit the requested deliverables through the available output tools. "
                "After submitting the deliverables, use the final reply only for a concise "
                "Markdown numbered list of the steps you took, in order. Keep deliverable "
                "contents in the tool outputs. Refer to files by their workspace-relative paths. "
                "The client receives the download links separately."
                "\n\nTrack the requirements of multi-step tasks with the todo tools. Verify the "
                "original request and finish the open todos before submitting the last required output. "
                "Keep working on missing deliverables while a reasonable approach remains. "
                "Investigate failures, fix recoverable errors, and try viable alternatives. "
                "If a concrete blocker prevents completion after reasonable recovery attempts, "
                "call give_up on its own and explain the blocker and what remains unfinished. "
                "\n\nRun Python commands with uv from the workspace. If a skill uses python or "
                "python3 directly, use uv run python with the same arguments. "
                "For packages needed beyond the preinstalled environment, create a workspace "
                "virtual environment with uv venv and install into it with uv pip install."
                + skill_instructions
            ),
            max_output_tokens=max_output_tokens,
            before_compaction_strategy=automatic_compaction,
            default_options={"store": False},
            skills_provider=skills_provider,
            # 文件工具仅操作一次性工作区，当前接口可以直接执行这些工具。
            file_access_store=store,
            file_access_disable_readonly_tool_approval=True,
            file_access_disable_write_tool_approval=True,
            todo_provider=todos,
            disable_mode=True,
            disable_file_memory=True,
            disable_web_search=True,
            tools=[*deliverables.tools, control.give_up, shell, *mcp_tools],
            context_providers=[TurnGuidanceProvider("xlaunch-turn-guidance")],
            middleware=[guard_tool_invocation],
        )
        session = agent.create_session()
        while True:
            try:
                async with agent.run(prompt, stream=True, session=session) as stream:
                    async for update in stream:
                        model_blocks.consume(update)
            except (ChatClientException, ModelResponseError):
                if control.interrupted:
                    break
                if not should_interrupt():
                    raise
                prompt = request.prompt
                continue
            finally:
                model_blocks.flush()

            if (
                control.interrupted
                or control.abandonment_reason is not None
                or not deliverables.pending
            ):
                break
            remaining_work = await describe_remaining_work(session)
            prompt = (
                "The goal is still open. Continue from your current progress. Remaining work:\n- "
                + "\n- ".join(remaining_work)
            )

    # 模型和 MCP 客户端关闭后，通知服务端 Worker 已执行完毕。
    if control.abandonment_reason is not None:
        emit(
            WorkerEvent(
                type="worker.abandoned", data={"reason": control.abandonment_reason}
            )
        )
    elif control.interrupted:
        interruption_reason = model_blocks.last_content or (
            "The run was forcibly interrupted with unfinished deliverables. "
            + " ".join(deliverables.pending.values())
        )
        emit(
            WorkerEvent(type="worker.interrupted", data={"reason": interruption_reason})
        )
    else:
        emit(WorkerEvent(type="worker.done"))


async def main() -> None:
    # 沙箱镜像为工作区设置了共享组，让 Shell 可以访问 Worker 创建的目录。
    os.umask(0o002)
    request_path = Path(REQUEST_FILE)
    try:
        request_data = await request_path.read_bytes()
    finally:
        # 请求文件只用于启动，即使读取失败也尝试删除。
        await request_path.unlink(missing_ok=True)
    request = WorkerRequest.model_validate_json(request_data)
    # 每次请求独占一个沙箱，工作区随沙箱销毁。
    try:
        await run(request, Path(WORKSPACE_DIR))
    except (ModelResponseError, ContextBudgetError) as exc:
        emit(WorkerEvent(type="worker.model_error", data={"reason": str(exc)}))
    except ChatClientException as exc:
        reason = describe_model_request_error(exc)
        emit(WorkerEvent(type="worker.model_error", data={"reason": reason}))
