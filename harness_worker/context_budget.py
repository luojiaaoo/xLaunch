"""用 vLLM 分词并组合 MAF 的上下文压缩策略。"""

from collections.abc import Iterator
from contextlib import contextmanager

from agent_framework import (
    SlidingWindowStrategy,
    SummarizationStrategy,
    SupportsChatGetResponse,
    TokenBudgetComposedStrategy,
    TokenizerProtocol,
    ToolResultCompactionStrategy,
)
from httpx import Client, HTTPError, HTTPStatusError


class ContextBudgetError(RuntimeError):
    """上下文预算配置或分词请求失败。"""


class VllmTokenizer(TokenizerProtocol):
    def __init__(self, client: Client) -> None:
        self.client = client

    def count_tokens(self, text: str) -> int:
        try:
            response = self.client.post(
                "/tokenize",
                json={"prompt": text, "add_special_tokens": False},
            )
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


@contextmanager
def create_automatic_compaction(
    *,
    context_tokens: int,
    output_tokens: int,
    summarizer: SupportsChatGetResponse,
) -> Iterator[TokenBudgetComposedStrategy]:
    input_tokens = context_tokens - output_tokens
    # 为逐条消息计数与网关实际聊天请求的差异留出余量。
    token_budget = input_tokens - max(256, (input_tokens + 9) // 10)
    if token_budget <= 0:
        raise ContextBudgetError("No context budget remains after reserving output.")

    with Client(base_url="http://vllm-tokenizer:8000", timeout=10.0) as client:
        tokenizer = VllmTokenizer(client)
        yield TokenBudgetComposedStrategy(
            token_budget=token_budget,
            tokenizer=tokenizer,
            strategies=[
                ToolResultCompactionStrategy(keep_last_tool_call_groups=1),
                SummarizationStrategy(
                    client=summarizer,
                    target_count=4,
                    threshold=2,
                    max_summary_input_tokens=min(8_000, token_budget),
                    tokenizer=tokenizer,
                ),
                SlidingWindowStrategy(keep_last_groups=20),
            ],
        )
