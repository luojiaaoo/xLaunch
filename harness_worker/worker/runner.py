"""在沙箱内运行 Agent，直至交付完成或主动放弃。"""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from json import dumps
from math import ceil
from pathlib import Path as SyncPath
from time import monotonic, time

from agent_framework import (
    AgentSession,
    ChatContext,
    ChatResponse,
    ChatResponseUpdate,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    Message,
    MiddlewareTermination,
    ResponseStream,
    SessionContext,
    SkillsProvider,
    TodoProvider,
    chat_middleware,
    create_harness_agent,
    function_middleware,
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
from .model import (
    ModelResponseError,
    create_model_client,
    describe_model_request_error,
)

TIMEOUT_NOTICE_SECONDS = 30
TIMEOUT_RESERVE_SECONDS = 10


async def finish_tool_loop() -> AsyncIterator[ChatResponseUpdate]:
    yield ChatResponseUpdate(finish_reason="stop")


async def run(request: WorkerRequest, workspace: Path) -> None:
    deadline_timestamp = float(os.environ["XLAUNCH_WORKER_DEADLINE"])
    deadline = monotonic() + (deadline_timestamp - time())
    give_up_at = deadline - TIMEOUT_RESERVE_SECONDS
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

    def should_give_up() -> bool:
        return bool(deliverables.pending) and monotonic() >= give_up_at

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

    @chat_middleware
    async def guide_model_turn(
        context: ChatContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        remaining = deadline - monotonic()
        if not deliverables.pending:
            context.options = {
                **(context.options or {}),
                "tools": [],
                "tool_choice": "none",
            }
            notice = (
                "All requested deliverables have been submitted. Give the final reply now, "
                "listing the steps you took in order."
            )
        elif remaining <= TIMEOUT_RESERVE_SECONDS:
            if (context.options or {}).get("tool_choice") == "none":
                # MAF 的收尾轮不能执行工具。先结束该轮，再由外层循环执行 give_up。
                context.result = ResponseStream(
                    finish_tool_loop(), finalizer=ChatResponse.from_updates
                )
                return
            context.options = {
                **(context.options or {}),
                "tools": [control.give_up],
                "tool_choice": {
                    "mode": "required",
                    "required_function_name": control.give_up.name,
                },
                "allow_multiple_tool_calls": False,
            }
            notice = (
                "The run is about to end. Call give_up immediately and explain "
                "the deadline and any unfinished work in its reason."
            )
        elif remaining <= TIMEOUT_NOTICE_SECONDS:
            seconds = ceil(remaining - TIMEOUT_RESERVE_SECONDS)
            notice = (
                f"Time limit approaching. You have about {seconds} seconds left to finish. "
                "Finish and submit the outstanding deliverables now."
            )
        else:
            await call_next()
            return

        if deliverables.pending:
            remaining_work = await describe_remaining_work(session)
            worklist = dumps(remaining_work, ensure_ascii=False).replace("<", r"\u003c")
            notice += f"\nCurrent unfinished work:\n{worklist}"

        reminder = Message(
            role="user",
            contents=[f"<system-reminder>\n{notice}\n</system-reminder>"],
        )
        # 将提醒标记为临时上下文，避免框架将其写入会话历史。
        reminder_context = SessionContext(
            session_id=session.session_id, input_messages=[]
        )
        reminder_context.extend_messages("xlaunch-reminder", [reminder])
        context.messages = [*context.messages, *reminder_context.get_messages()]
        await call_next()

    @function_middleware
    async def guard_tool_invocation(
        context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        model_blocks.flush()
        if control.abandonment_reason is not None:
            context.result = "The goal has already been abandoned."
            return
        if not deliverables.pending:
            context.result = "All requested deliverables have been submitted. Give the final reply now."
            return
        name = context.function.name
        # 请求可能在截止前已经发出，但其他工具在最后阶段不能再启动。
        if should_give_up() and name != control.give_up.name:
            context.result = "The run is about to end. Call give_up now."
            return
        if name in private_tools or name.startswith("todos_"):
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
                "Use give_up when a concrete blocker makes the goal impossible to complete "
                "after all reasonable recovery attempts, or when a deadline reminder directs you "
                "to stop with unfinished work. Call give_up on its own and explain the blocker "
                "and remaining work in its reason argument."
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
            middleware=[guide_model_turn, guard_tool_invocation],
        )
        session = agent.create_session()
        while True:
            try:
                async for update in agent.run(prompt, stream=True, session=session):
                    model_blocks.consume(update)
            finally:
                model_blocks.flush()
            if control.abandonment_reason is not None or not deliverables.pending:
                break
            if should_give_up():
                prompt = "The run is about to end. Call give_up now."
                continue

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
