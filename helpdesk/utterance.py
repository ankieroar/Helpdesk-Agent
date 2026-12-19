"""Recognize common chat requests and identify lookup codes in the current message."""

import re
import unicodedata
from typing import Literal

from .schemas import ORDER_ID_PATTERN, Intent
from .tools import SKU_PATTERN

LookupIntent = Literal["order_status", "stock_check"]
_CODE = re.compile(r"\b(?=[A-Z][A-Z0-9-]*[0-9])[A-Z][A-Z0-9-]{1,23}\b")


def normalize(question: str) -> str:
    text = "".join(
        char for char in unicodedata.normalize("NFD", question.casefold())
        if not unicodedata.combining(char)
    ).replace("đ", "d")
    return " ".join(text.split())


def code_candidates(question: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_CODE.findall(question.upper())))


def lookup_codes(question: str, intent: LookupIntent) -> tuple[str, ...]:
    pattern = ORDER_ID_PATTERN if intent == "order_status" else SKU_PATTERN
    return tuple(code for code in code_candidates(question) if re.fullmatch(pattern, code))


def is_code_reply(question: str, code: str) -> bool:
    text = normalize(question).strip(" .!?,")
    return re.fullmatch(rf"(?:(?:ma(?: don| sku)?|sku)(?: la)?\s*:?\s*)?{code.casefold()}", text) is not None


def is_introduction(question: str) -> bool:
    return re.search(
        r"\b(?:(?:ban|sal) (?:la ai|ten gi|la gi|lam duoc gi)|gioi thieu ve ban|who are you)\b",
        normalize(question),
    ) is not None


def infer_intent(question: str, pending: LookupIntent | None = None) -> Intent:
    text = normalize(question)
    codes = code_candidates(question)
    has_order_code = any(code.startswith("TM") for code in codes)
    if any(
        phrase in text
        for phrase in ("chinh sach", "bao hanh", "dieu kien", "quy dinh", "nang cap", "cai dat", "loai tru")
    ) or ("trong bao lau" in text and not has_order_code):
        return "policy_question"
    if "hoan tien" in text or "lay lai tien" in text:
        return "refund_request"
    if any(phrase in text for phrase in ("muon doi", "doi may", "tra hang", "tra lai")):
        return "return_request"
    if any(phrase in text for phrase in ("con hang", "ton kho", "het hang")) or re.search(r"\bsku\b", text):
        return "stock_check"
    if re.search(r"\b(don|giao hang|van chuyen)\b", text):
        return "order_status"

    if pending and len(codes) == 1 and is_code_reply(question, codes[0]):
        return pending
    if has_order_code:
        return "order_status"
    if any(code.startswith(("LT", "PC")) for code in codes):
        return "stock_check"
    if pending and (codes or re.search(r"\b(ma|tra|kiem tra)\b", text)):
        return pending
    return "unknown"
