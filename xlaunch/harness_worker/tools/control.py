"""Agent 的运行控制工具。"""

from agent_framework import tool


class RunControl:
    """保存单次 Worker 运行的主动放弃状态。"""

    def __init__(self) -> None:
        self.abandoned = False

        @tool
        async def give_up() -> str:
            """End the run as a last resort when a concrete blocker makes the goal impossible to complete after all reasonable recovery attempts."""
            self.abandoned = True
            return "Goal abandoned."

        self.give_up = give_up
