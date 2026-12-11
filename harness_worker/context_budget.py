"""组合 MAF 的上下文压缩策略并按字符数估算 token。"""

from agent_framework import (
    CharacterEstimatorTokenizer,
    SlidingWindowStrategy,
    SummarizationStrategy,
    SupportsChatGetResponse,
    TokenBudgetComposedStrategy,
    ToolResultCompactionStrategy,
)


class ContextBudgetError(RuntimeError):
    """上下文预算配置不足。"""


def create_automatic_compaction(
    *,
    context_tokens: int,
    output_tokens: int,
    summarizer: SupportsChatGetResponse,
) -> TokenBudgetComposedStrategy:
    input_tokens = context_tokens - output_tokens
    # 为本地估算与网关实际用量的差异留出余量。
    token_budget = input_tokens - max(256, (input_tokens + 9) // 10)
    if token_budget <= 0:
        raise ContextBudgetError("No context budget remains after reserving output.")

    tokenizer = CharacterEstimatorTokenizer()
    return TokenBudgetComposedStrategy(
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
