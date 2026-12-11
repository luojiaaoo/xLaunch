"""通过独立的 vLLM 分词服务控制模型请求的上下文预算。"""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, cast

from agent_framework import (
    AgentSession,
    ChatContext,
    ContextProvider,
    Message,
    SessionContext,
    SupportsAgentRun,
    ToolResultCompactionStrategy,
    TruncationStrategy,
    annotate_message_groups,
    apply_compaction,
    chat_middleware,
    included_messages,
)
from agent_framework.openai import OpenAIChatCompletionClient
from httpx import AsyncClient, HTTPError, HTTPStatusError

TOKENIZE_CHAT_FIELDS = (
    "messages",
    "tools",
    "add_generation_prompt",
    "continue_final_message",
    "add_special_tokens",
    "chat_template",
    "chat_template_kwargs",
    "response_format",
    "media_io_kwargs",
    "mm_processor_kwargs",
)


class ContextBudgetError(RuntimeError):
    """分词服务失败或压缩后仍超出上下文预算。"""


class ContextBudgetProvider(ContextProvider):
    def __init__(
        self,
        *,
        tokenizer_client: AsyncClient,
        context_tokens: int,
        output_tokens: int,
    ) -> None:
        super().__init__("xlaunch_context_budget")
        input_tokens = context_tokens - output_tokens
        # 给分词服务与推理网关之间的部署差异留出余量。
        self.input_limit = input_tokens - max(256, (input_tokens + 9) // 10)
        if self.input_limit <= 0:
            raise ContextBudgetError(
                "No context budget remains after reserving output."
            )
        self.tokenizer_client = tokenizer_client
        self.compact_tool_results = ToolResultCompactionStrategy(
            keep_last_tool_call_groups=4,
        )

    async def _vllm_tokenize(self, payload: dict[str, Any]) -> int:
        try:
            response = await self.tokenizer_client.post("/tokenize", json=payload)
            response.raise_for_status()
            data = response.json()
        except HTTPStatusError as exc:
            status = exc.response.status_code
            raise ContextBudgetError(f"vLLM tokenizer returned HTTP {status}.") from exc
        except HTTPError as exc:
            raise ContextBudgetError(
                f"vLLM tokenizer request failed ({type(exc).__name__})."
            ) from exc
        except ValueError as exc:
            raise ContextBudgetError("vLLM tokenizer returned invalid JSON.") from exc
        count = data.get("count") if isinstance(data, dict) else None
        if type(count) is not int or count < 0:
            raise ContextBudgetError("vLLM tokenizer returned an invalid token count.")
        return count

    async def _count_request(
        self,
        client: OpenAIChatCompletionClient,
        messages: list[Message],
        options: Mapping[str, Any],
    ) -> int:
        # MAF 未公开 OpenAI 请求体的序列化接口。复用转换以计入指令、工具和思考字段。
        request = client._prepare_options(included_messages(messages), options)
        # 省略推理模型 ID，由 vLLM 使用 VLLM_TOKENIZER_MODEL 选定的仓库。
        payload = {key: request[key] for key in TOKENIZE_CHAT_FIELDS if key in request}
        return await self._vllm_tokenize(payload)

    async def before_run(
        self,
        *,
        agent: SupportsAgentRun,
        session: AgentSession,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        @chat_middleware
        async def compact_request(
            chat: ChatContext, call_next: Callable[[], Awaitable[None]]
        ) -> None:
            await self._compact_request(chat)
            await call_next()

        # 让 MAF 先为每次模型调用补齐历史、指令和工具，再计算 token。
        context.extend_middleware(self.source_id, compact_request)

    async def _compact_request(self, context: ChatContext) -> None:
        client = cast(OpenAIChatCompletionClient, context.client)
        options = context.options or {}

        async def fit_context(history: list[Message]) -> bool:
            count = await self._count_request(client, history, options)
            if count <= self.input_limit:
                return False

            if await self.compact_tool_results(history):
                annotate_message_groups(history)
                count = await self._count_request(client, history, options)

            while count > self.input_limit:
                # 按完整消息组删除旧历史，每轮重新向 vLLM 查询实际 token 数。
                keep = max(1, len(included_messages(history)) // 2)
                truncate = TruncationStrategy(
                    max_n=keep,
                    compact_to=keep,
                    preserve_first_user_group=True,
                )
                if not await truncate(history):
                    raise ContextBudgetError(
                        "Model request exceeds the input budget after compaction "
                        f"({count} tokens, {self.input_limit} available)."
                    )
                count = await self._count_request(client, history, options)
            return True

        context.messages = await apply_compaction(
            list(context.messages), strategy=fit_context
        )
