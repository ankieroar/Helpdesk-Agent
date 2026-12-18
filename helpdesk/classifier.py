"""Classify a customer message with the school's API or an injected completion."""

import argparse
import json
import re
import sys
from collections.abc import Callable

from openai import APIError
from pydantic import ValidationError

from .model import ModelProtocolError, school_chat
from .schemas import ORDER_ID_PATTERN, PHONE_PATTERN, IntentResult

Completion = Callable[[str, str], str]
MAX_RETRIES = 2
DEMO_QUESTION = "Đơn tm1001 giao đến đâu rồi? SĐT 0000000000."


class ClassificationError(Exception):
    """The model did not return a valid result within the retry limit."""


def classify(
    question: str, complete: Completion, *, max_retries: int = MAX_RETRIES
) -> IntentResult:
    if not question.strip():
        raise ValueError("Hãy nhập câu hỏi của khách hàng.")
    if not 0 <= max_retries <= MAX_RETRIES:
        raise ValueError("max_retries must be between 0 and 2")

    prompt = (
        "Bạn là SAL, trợ lý của cửa hàng CNTNUS Tech. Phân loại mục đích chính của khách.\n"
        "order_status: tra trạng thái đơn. stock_check: hỏi tồn kho.\n"
        "policy_question: hỏi quy định chung như bảo hành hoặc điều kiện đổi trả.\n"
        "return_request: muốn đổi hoặc trả hàng. refund_request: muốn hoàn tiền.\n"
        "unknown: câu ngoài phạm vi hoặc chưa rõ ý.\n"
        "Một mã đơn TM đứng riêng cũng là order_status, một SKU LT hoặc PC đứng riêng là stock_check. "
        "Câu 'tra đơn ABC1222 giúp' là order_status với order_id null vì mã không hợp lệ.\n"
        "Trích mã đơn TM và 4 chữ số, và số điện thoại 10 chữ số bắt đầu bằng 0, "
        "nếu chúng xuất hiện trong câu hỏi. Dùng null cho trường thiếu hoặc không rõ. "
        "Trả cả ba khóa. Trả duy nhất một JSON theo schema, không dùng khối Markdown.\n"
        + json.dumps(IntentResult.model_json_schema(), ensure_ascii=False)
    )
    order_ids = set(re.findall(rf"\b{ORDER_ID_PATTERN}\b", question.upper()))
    phones = set(re.findall(rf"\b{PHONE_PATTERN}\b", question))
    feedback = ""
    for _ in range(max_retries + 1):
        response = complete(prompt + feedback, question)
        try:
            result = IntentResult.model_validate_json(response)
        except ValidationError:
            feedback = "\nPhản hồi trước sai schema. Trả lại đúng ba khóa và đúng kiểu JSON."
            continue
        if (result.order_id is not None and result.order_id not in order_ids) or (
            result.phone is not None and result.phone not in phones
        ):
            feedback = "\nChỉ dùng mã đơn và số điện thoại có trong câu khách gửi."
            continue
        if (result.order_id is None and len(order_ids) == 1) or (
            result.phone is None and len(phones) == 1
        ):
            feedback = "\nCâu hỏi có trường định danh rõ ràng. Trích giá trị còn thiếu."
            continue
        return result

    raise ClassificationError("schema_error: Model chưa trả được phân loại hợp lệ.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Phân loại yêu cầu của khách CNTNUS Tech")
    parser.add_argument("question", nargs="?", help="Câu hỏi gửi tới API trường")
    parser.add_argument("--demo", action="store_true", help="Chạy câu mẫu và phản hồi có sẵn")
    args = parser.parse_args()
    if args.demo and args.question is not None:
        parser.error("Chế độ --demo dùng câu hỏi có sẵn.")
    if not args.demo and args.question is None:
        parser.error("Hãy nhập một câu hỏi hoặc dùng --demo.")

    try:
        if args.demo:
            print("Demo offline dùng phản hồi có sẵn.", file=sys.stderr)
            result = classify(
                DEMO_QUESTION,
                lambda _prompt, _question: (
                    '{"intent":"order_status","order_id":"tm1001","phone":"0000000000"}'
                ),
            )
        else:
            with school_chat() as chat:
                def complete(prompt: str, question: str) -> str:
                    reply = chat([
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": question},
                    ])
                    return reply.content if not reply.tool_calls else ""

                result = classify(args.question, complete)
    except (ClassificationError, ModelProtocolError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    except APIError as error:
        print(f"Không gọi được API trường ({type(error).__name__}).", file=sys.stderr)
        return 1

    print(result.model_dump_json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
