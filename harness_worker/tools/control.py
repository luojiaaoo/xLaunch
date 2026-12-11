"""Agent 的运行控制工具。"""

from typing import Annotated

from agent_framework import tool
from pydantic import StringConstraints


class RunControl:
    """保存单次 Worker 运行的主动放弃状态。"""

    def __init__(self) -> None:
        self.abandonment_reason: str | None = None

        @tool
        async def give_up(
            reason: Annotated[
                str,
                StringConstraints(strip_whitespace=True, min_length=1, max_length=1024),
            ],
        ) -> str:
            """End the run when a blocker or the approaching deadline prevents completion. Explain the cause and what remains unfinished in reason."""
            self.abandonment_reason = reason
            return "Goal abandoned."

        self.give_up = give_up
