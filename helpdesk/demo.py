"""Offline replies for the lab examples and the local chat interface."""

import json
import re
from typing import Any

from .model import Message, ModelReply, ToolCall
from .schemas import PHONE_PATTERN, IntentResult
from .utterance import infer_intent, lookup_codes

DEMO_QUESTIONS = {
    "order": "Đơn TM1001 của mình đến đâu rồi, SĐT 0000000000?",
    "stock": "Laptop LT01 còn bao nhiêu chiếc?",
    "missing-order": "Tra giúp mình xem đơn đang ở đâu?",
}


def offline_chat(messages: list[Message], tools: list[dict[str, Any]] | None) -> ModelReply:
    question = next(message["content"] for message in messages if message["role"] == "user")
    if tools is None:
        order_ids = lookup_codes(question, "order_status")
        phone = re.search(rf"\b{PHONE_PATTERN}\b", question)
        intent = IntentResult(
            intent=infer_intent(question),
            order_id=order_ids[0] if len(order_ids) == 1 else None,
            phone=phone[0] if phone else None,
        )
        return ModelReply(content=intent.model_dump_json())
    if messages[-1]["role"] == "tool":
        return ModelReply(content="Đã nhận kết quả tra cứu.")

    tool_name = tools[0]["function"]["name"]
    if tool_name == "track_order":
        code = next(iter(lookup_codes(question, "order_status")), None)
        arguments = {"order_id": code}
    else:
        code = next(iter(lookup_codes(question, "stock_check")), None)
        arguments = {"sku": code}
    return ModelReply(tool_calls=(ToolCall(f"demo-{len(messages)}", tool_name, json.dumps(arguments)),))
