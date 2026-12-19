"""Prompt templates and controlled baseline/after variants for SAL (A4.2)."""

import json

from .contracts import PromptVariant
from .schemas import IntentResult

BASE_CLASSIFY_PROMPT = (
    "Bạn là SAL, trợ lý của cửa hàng CNTNUS Tech. Phân loại mục đích chính của khách.\n"
    "order_status: tra trạng thái đơn. stock_check: hỏi tồn kho.\n"
    "policy_question: hỏi quy định chung như bảo hành hoặc điều kiện đổi trả.\n"
    "return_request: muốn đổi hoặc trả hàng. refund_request: muốn hoàn tiền.\n"
    "unknown: câu ngoài phạm vi hoặc chưa rõ ý.\n"
    "Một mã đơn TM đứng riêng cũng là order_status, một SKU LT hoặc PC đứng riêng là stock_check. "
    "Câu 'tra đơn ABC1222 giúp' là order_status với order_id null vì mã không hợp lệ.\n"
)

# Controlled single-factor change for eval comparison (baseline vs after):
# one clarifying example separating policy questions from actual return requests.
AFTER_VARIANT_EXAMPLE = (
    "Câu 'Đổi máy trong bao lâu, có cần xác nhận lỗi không?' là policy_question; "
    "câu 'Laptop đơn TM1015 bị lỗi phần cứng, mình muốn đổi máy' là return_request.\n"
)

CLASSIFY_FORMAT_SUFFIX = (
    "Trích mã đơn TM và 4 chữ số, và số điện thoại 10 chữ số bắt đầu bằng 0, "
    "nếu chúng xuất hiện trong câu hỏi. Dùng null cho trường thiếu hoặc không rõ. "
    "Trả cả ba khóa. Trả duy nhất một JSON theo schema, không dùng khối Markdown.\n"
)


def build_classify_prompt(variant: PromptVariant = "baseline") -> str:
    """Return the classification system prompt for the requested eval variant."""
    if variant not in {"baseline", "after"}:
        raise ValueError(f"Unsupported prompt variant: {variant}")
    extra = AFTER_VARIANT_EXAMPLE if variant == "after" else ""
    return (
        BASE_CLASSIFY_PROMPT
        + extra
        + CLASSIFY_FORMAT_SUFFIX
        + json.dumps(IntentResult.model_json_schema(), ensure_ascii=False)
    )
