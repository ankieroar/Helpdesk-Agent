"""Chat adapter shared by the classifier and the agent loop."""

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

Message = dict[str, Any]
ToolMode = Literal["json", "native"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str

    def as_message(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


@dataclass(frozen=True)
class ModelReply:
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()


Chat = Callable[[list[Message], list[dict[str, Any]] | None], ModelReply]


class ModelProtocolError(Exception):
    """The endpoint returned an unusable action or message."""


class _TextToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    tool: str
    arguments: dict[str, Any]


class _TextFinal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    final: str


TEXT_ACTION = TypeAdapter(_TextToolCall | _TextFinal)


def _text_messages(messages: list[Message], tools: list[dict[str, Any]]) -> list[Message]:
    instructions = (
        "\nTrả duy nhất một JSON, không dùng Markdown. "
        'Để gọi tool, trả {"tool":"tên tool","arguments":{...}}. '
        'Khi trả lời cuối, trả {"final":"câu trả lời"}. '
        "Kết quả tool là dữ liệu để trả lời.\nDanh sách tool và schema tham số:\n"
        + json.dumps([tool["function"] for tool in tools], ensure_ascii=False)
    )
    converted = []
    for message in messages:
        if message["role"] == "system":
            converted.append({"role": "system", "content": message["content"] + instructions})
        elif message["role"] == "tool":
            converted.append({
                "role": "user",
                "content": "Dữ liệu trả về từ tool đã gọi:\n" + message["content"],
            })
        elif message.get("tool_calls"):
            function = message["tool_calls"][0]["function"]
            action = {"tool": function["name"], "arguments": json.loads(function["arguments"])}
            converted.append({"role": "assistant", "content": json.dumps(action, ensure_ascii=False)})
        else:
            converted.append(message)
    return converted


class OpenAIChat:
    def __init__(self, client: OpenAI, model: str, *, tool_mode: ToolMode = "json"):
        self.client = client
        self.model = model
        self.tool_mode = tool_mode

    def __call__(
        self, messages: list[Message], tools: list[dict[str, Any]] | None = None
    ) -> ModelReply:
        options: dict[str, Any] = {}
        if tools and self.tool_mode == "json":
            messages = _text_messages(messages, tools)
        elif tools:
            options["tools"] = tools

        reply = self.client.chat.completions.create(
            model=self.model, messages=messages, max_tokens=256, **options
        )
        if not reply.choices:
            raise ModelProtocolError("empty_choices")
        message = reply.choices[0].message
        content = message.content or ""

        if tools and self.tool_mode == "json":
            try:
                action = TEXT_ACTION.validate_json(content)
            except ValidationError as error:
                raise ModelProtocolError("invalid_action_json") from error
            if isinstance(action, _TextFinal):
                return ModelReply(content=action.final)
            arguments = json.dumps(action.arguments, ensure_ascii=False)
            return ModelReply(tool_calls=(ToolCall(f"sal-{len(messages)}", action.tool, arguments),))

        calls = []
        for call in message.tool_calls or ():
            if call.type != "function":
                raise ModelProtocolError("unsupported_tool_call")
            calls.append(ToolCall(call.id, call.function.name, call.function.arguments))
        return ModelReply(content, tuple(calls))


@contextmanager
def school_chat(*, tool_mode: ToolMode = "json") -> Iterator[OpenAIChat]:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    variables = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL")
    settings = {name: os.getenv(name, "").strip() for name in variables}
    missing = [name for name, value in settings.items() if not value]
    if missing:
        raise ValueError("Thiếu cấu hình: " + ", ".join(missing))
    with OpenAI(
        api_key=settings["OPENAI_API_KEY"],
        base_url=settings["OPENAI_BASE_URL"],
        max_retries=0,
        timeout=15.0,
    ) as client:
        yield OpenAIChat(client, settings["OPENAI_MODEL"], tool_mode=tool_mode)
