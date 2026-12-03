"""连接当前运行的远程 MCP 服务。"""

from contextlib import AsyncExitStack

from agent_framework import MCPStreamableHTTPTool
from mcp import Client
from mcp.client.sse import sse_client

from harness_worker.protocol import McpServer


async def connect_mcp_tool(
    connections: AsyncExitStack, name: str, config: McpServer
) -> MCPStreamableHTTPTool:
    url = str(config.url)
    sse_session = None
    if config.type == "sse":
        # 旧版 SSE 使用独立的 GET 事件流和消息 POST 端点。
        sse_session = await connections.enter_async_context(
            Client(sse_client(url, headers=config.headers), mode="legacy")
        )

    return await connections.enter_async_context(
        MCPStreamableHTTPTool(
            name=name,
            url=url if sse_session is None else None,
            mcp_client=sse_session,
            tool_name_prefix=f"mcp_{name}",
            static_headers=config.headers if sse_session is None else None,
            load_prompts=False,
        )
    )
