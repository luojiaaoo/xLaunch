"""Agent 的运行控制状态。"""

from typing import Annotated

from agent_framework import tool
from pydantic import StringConstraints


class RunControl:
    """记录单次 Worker 运行的主动放弃和强制打断状态。"""

    def __init__(self) -> None:
        self.interrupted = False
        self.abandonment_reason: str | None = None

        @tool
        async def give_up(
            reason: Annotated[
                str,
                StringConstraints(strip_whitespace=True, min_length=1, max_length=1024),
            ],
        ) -> str:
            """End the run when a concrete blocker prevents completion. Explain the cause and what remains unfinished in reason."""
            self.abandonment_reason = reason
            return "Goal abandoned."

        self.give_up = give_up
