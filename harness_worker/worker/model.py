"""模型客户端配置、思考字段兼容和模型错误处理。"""

import os
from collections.abc import Awaitable, Callable
from typing import Any

from agent_framework import ChatContext, ChatResponse, Content, Message, chat_middleware
from agent_framework.exceptions import ChatClientException
from agent_framework.openai import OpenAIChatCompletionClient

REASONING_FIELD = "provider_reasoning_field"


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


def create_model_client() -> OpenAIChatCompletionClient:
    return OpenAIChatCompletionClient(
        model=os.environ["OPENAI_MODEL"],
        base_url=os.environ["OPENAI_BASE_URL"],
        api_key=os.environ.pop("OPENAI_API_KEY"),
        response_parser=parse_reasoning,
        message_preparer=prepare_reasoning,
        middleware=[check_model_response],
        function_invocation_configuration={
            "max_iterations": 9999,
        },
    )


def describe_model_request_error(exc: ChatClientException) -> str:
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
    return reason
