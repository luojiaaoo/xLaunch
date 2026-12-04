"""连接当前运行的远程 MCP 服务。"""

from contextlib import AsyncExitStack
from json import dumps, loads

from agent_framework import Content, MCPStreamableHTTPTool
from mcp import Client, types
from mcp.client.sse import sse_client

from harness_worker.protocol import McpServer


class _McpTool(MCPStreamableHTTPTool):
    def _parse_tool_result_from_mcp(
        self, result: types.CallToolResult
    ) -> list[Content]:
        contents = super()._parse_tool_result_from_mcp(result)
        for content in contents:
            if content.type == "text" and content.text is not None:
                try:
                    text = dumps(
                        loads(content.text), ensure_ascii=False, allow_nan=False
                    )
                    # 检查 JSON 解码后是否含有无法按 UTF-8 发送的孤立代理字符。
                    text.encode("utf-8")
                except (ValueError, RecursionError):
                    continue
                content.text = text
        return contents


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
        _McpTool(
            name=name,
            url=url if sse_session is None else None,
            mcp_client=sse_session,
            tool_name_prefix=f"mcp_{name}",
            static_headers=config.headers if sse_session is None else None,
            load_prompts=False,
            tool_result_content="structured_first",
        )
    )
