"""在沙箱内推进任务目标，并通过标准输出发送模型内容和交付事件。"""

import os
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from json import dumps
from math import ceil
from pathlib import Path as SyncPath
from time import monotonic, time
from typing import Any, Literal

from agent_framework import (
    AgentSession,
    ChatContext,
    ChatResponse,
    Content,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    FunctionTool,
    Message,
    MiddlewareTermination,
    SessionContext,
    SkillsProvider,
    TodoProvider,
    chat_middleware,
    create_harness_agent,
    function_middleware,
)
from agent_framework.exceptions import ChatClientException
from agent_framework.openai import OpenAIChatCompletionClient
from anyio import Path
from asyncer import runnify
from pydantic import JsonValue
from pydantic_core import to_jsonable_python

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
from harness_worker.tools.outputs import output_file_tool, structured_output_tool
from harness_worker.tools.shell import shell_tool

REASONING_FIELD = "provider_reasoning_field"
TIMEOUT_NOTICE_SECONDS = 30
TIMEOUT_RESERVE_SECONDS = 10


class ModelResponseError(RuntimeError):
    """模型流结束时未提供可继续处理的响应。"""


def validate_model_response(response: ChatResponse[Any]) -> None:
    match response.finish_reason:
        case "stop" | "tool_calls":
            return
        case "length":
            reason = "Model output was truncated at the token limit."
        case "content_filter":
            reason = "Model output was blocked by the provider's content filter."
        case None:
            reason = "Model stream ended without a finish reason."
        case other:
            reason = f"Model stopped with an unexpected finish reason ({other})."
    raise ModelResponseError(reason)


@chat_middleware
async def check_model_response(
    context: ChatContext, call_next: Callable[[], Awaitable[None]]
) -> None:
    # 在每次模型调用结束时检查，包括工具执行之后的后续调用。
    context.stream_result_transforms.append(validate_model_response)
    await call_next()


def emit(event: WorkerEvent) -> None:
    # 用 ASCII 转义保留中文等字符，避免标准输出分块时切断 UTF-8 字符。
    print(event.model_dump_json(ensure_ascii=True), flush=True)


def parse_reasoning(message: object, contents: list[Content]) -> list[Content]:
    for field in ("reasoning_content", "reasoning"):
        value = getattr(message, field, None)
        if isinstance(value, str) and value:
            return [
                Content.from_text_reasoning(
                    text=value, additional_properties={REASONING_FIELD: field}
                ),
                *contents,
            ]
    return contents


def prepare_reasoning(
    message: Message, prepared: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    fields: dict[str, str] = {}
    for content in message.contents:
        if content.type != "text_reasoning" or not content.text:
            continue
        field = content.additional_properties.get(REASONING_FIELD)
        if field is None:
            continue
        # Chat Completions 客户端把思考文本转成独立消息。将它放回服务商字段。
        reasoning_message = [{"type": "text", "text": content.text}]
        for index, item in enumerate(prepared):
            if (
                item.get("role") == "assistant"
                and item.get("content") in (content.text, reasoning_message)
                and "tool_calls" not in item
            ):
                prepared.pop(index)
                break
        fields[field] = fields.get(field, "") + content.text
    if fields:
        if not prepared:
            prepared.append({"role": "assistant", "content": ""})
        target = next((item for item in prepared if "tool_calls" in item), prepared[-1])
        target.update(fields)
    return prepared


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
    pending_outputs: dict[str, str] = {}
    remaining_files = set(request.output_files or ())

    def should_give_up() -> bool:
        return bool(pending_outputs) and monotonic() >= give_up_at

    def emit_file_output(path: str) -> None:
        emit(WorkerEvent(type="output.file", data={"path": path}))
        remaining_files.remove(path)
        if remaining_files:
            paths = dumps(sorted(remaining_files), ensure_ascii=False)
            pending_outputs["output.file"] = (
                f"Submit the remaining output files: {paths}"
            )
            return
        pending_outputs.pop("output.file", None)

    def emit_structured_output(data: dict[str, JsonValue]) -> None:
        emit(WorkerEvent(type="output.structured", data={"data": data}))
        pending_outputs.pop("output.structured", None)

    output_tools: list[FunctionTool] = []
    if request.output_files is not None:
        output_tools.append(
            output_file_tool(
                SyncPath(workspace), emit_file_output, output_files=request.output_files
            )
        )
        paths = dumps(request.output_files, ensure_ascii=False)
        pending_outputs["output.file"] = f"Submit the requested output files: {paths}"
        prompt += (
            "\n\nBefore finishing, call output_file once for each of the following "
            "workspace-relative paths. Submit each file once after writing its final contents. "
            "If the tool reports an error, check the file and retry.\n" + paths
        )
    output_schema = request.output_schema
    if output_schema is not None:
        output_tools.append(
            structured_output_tool(output_schema, emit_structured_output)
        )
        pending_outputs["output.structured"] = "Submit valid structured output."
        prompt += (
            "\n\nAfter completing the task and submitting any requested files, call "
            "output_structured_data using its native JSON arguments. Submit an object "
            "matching the following JSON Schema.\n"
            + dumps(output_schema, ensure_ascii=False)
        )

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
        return [*pending_outputs.values(), *pending_todos]

    control = RunControl()
    private_tools = {tool.name for tool in [*output_tools, control.give_up]}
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

    block_type: Literal["reasoning", "content"] | None = None
    block_parts: list[str] = []

    def flush_model_block() -> None:
        nonlocal block_type
        if block_type is not None:
            field = "content" if block_type == "content" else "text"
            emit(WorkerEvent(type=block_type, data={field: "".join(block_parts)}))
            block_parts.clear()
            block_type = None

    @chat_middleware
    async def guide_model_turn(
        context: ChatContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        remaining = deadline - monotonic()
        if not pending_outputs:
            context.options = {
                **(context.options or {}),
                "tools": [],
                "tool_choice": "none",
            }
            notice = (
                "All requested deliverables have been submitted. Give the final reply now, "
                "listing the steps you took in order."
            )
        elif should_give_up():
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

        if pending_outputs:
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
    async def stream_tool_invocation(
        context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]]
    ) -> None:
        flush_model_block()
        if control.abandonment_reason is not None:
            context.result = "The goal has already been abandoned."
            return
        if not pending_outputs:
            context.result = (
                "All requested deliverables have been submitted. Give the final reply now."
            )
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
        call_id = context.metadata["call_id"]
        data = {"call_id": call_id, "name": name}
        arguments = to_jsonable_python(context.arguments)
        emit(WorkerEvent(type="tool.started", data={**data, "arguments": arguments}))
        try:
            await call_next()
        except Exception as exc:
            emit(
                WorkerEvent(
                    type="tool.completed",
                    data={
                        **data,
                        "ok": False,
                        "result": None,
                        "error": type(exc).__name__,
                    },
                )
            )
            raise
        result = Content.from_function_result(call_id, result=context.result).result
        emit(
            WorkerEvent(
                type="tool.completed", data={**data, "ok": True, "result": result}
            )
        )

    max_output_tokens = int(os.environ["XLAUNCH_MAX_OUTPUT_TOKENS"])
    async with AsyncExitStack() as connections:
        client = OpenAIChatCompletionClient(
            model=os.environ["OPENAI_MODEL"],
            base_url=os.environ["OPENAI_BASE_URL"],
            api_key=os.environ.pop("OPENAI_API_KEY"),
            response_parser=parse_reasoning,
            message_preparer=prepare_reasoning,
            middleware=[check_model_response],
            function_invocation_configuration={
                "max_iterations": 40,
            },
        )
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
            tools=[*output_tools, control.give_up, shell, *mcp_tools],
            middleware=[guide_model_turn, stream_tool_invocation],
        )
        session = agent.create_session()
        while True:
            try:
                async for update in agent.run(prompt, stream=True, session=session):
                    for content in update.contents:
                        if content.type == "function_call":
                            flush_model_block()
                        if (
                            content.type not in {"text_reasoning", "text"}
                            or not content.text
                        ):
                            continue
                        next_type = (
                            "reasoning"
                            if content.type == "text_reasoning"
                            else "content"
                        )
                        if next_type != block_type:
                            flush_model_block()
                            block_type = next_type
                        block_parts.append(content.text)
                    if update.finish_reason is not None:
                        flush_model_block()
            finally:
                flush_model_block()
            if control.abandonment_reason is not None or not pending_outputs:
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
        cause = exc.__cause__ or exc
        status = getattr(cause, "status_code", None)
        request_id = getattr(cause, "request_id", None)
        reason = f"Model request failed ({type(cause).__name__}"
        if status is not None:
            reason += f", HTTP {status}"
        if request_id:
            reason += f", request_id={request_id}"
        reason += ")"
        # 鉴权错误的响应可能回显密钥的一部分。
        if status not in {401, 403} and (detail := str(cause).strip()):
            reason += f": {detail}"
        if status is None and (transport_error := cause.__cause__) is not None:
            reason += f" ({type(transport_error).__name__}: {transport_error})"
        emit(WorkerEvent(type="worker.model_error", data={"reason": reason}))


if __name__ == "__main__":
    runnify(main)()
