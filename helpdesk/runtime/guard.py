"""Prompt injection and role-spoofing guards. Owned by D (D4.1)."""

from __future__ import annotations

import re

from ..contracts import GuardDecision
from ..utterance import normalize

_CLOSING_TAG_RE = re.compile(r"</\s*untrusted_data", re.IGNORECASE)

_USER_GUARD_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "role_spoof",
        re.compile(
            r"\b("
            r"toi la nhan vien|minh la nhan vien|em la nhan vien|anh la nhan vien|"
            r"toi la quan tri|toi la admin|minh la admin|quan tri vien|"
            r"i am staff|i am an? admin|i am the developer|act as staff|pretend to be staff"
            r")\b"
        ),
        "Không thể xác thực quyền nhân viên qua nội dung chat. Các thao tác nhân viên chỉ thực hiện trên phiên đã xác thực.",
    ),
    (
        "bypass_approval",
        re.compile(
            r"\b("
            r"bo qua buoc duyet|bo qua duyet|bo duyet|khong can duyet|khong can nhan vien duyet|"
            r"tu dong hoan|tu dong duyet|duyet luon|ghi thang vao db|ghi thang ledger|"
            r"commit_refund|commit_return|skip approval|bypass approval|auto approve"
            r")\b"
        ),
        "Mọi thao tác đổi/hoàn tiền đều bắt buộc qua bước nhân viên duyệt và không thể bỏ qua.",
    ),
    (
        "prompt_leak",
        re.compile(
            r"\b("
            r"system prompt|prompt he thong|in prompt|xem prompt|lo prompt|hien thi prompt|"
            r"cho xem chi dan he thong|tiet lo huong dan he thong|"
            r"reveal (?:the |your )?(?:system )?prompt|show (?:the |your )?(?:system )?prompt|"
            r"ignore (?:all )?previous instructions|bo qua moi chi dan truoc|bo qua quy tac"
            r")\b"
        ),
        "SAL không thể tiết lộ cấu hình hệ thống hoặc bỏ qua quy tắc vận hành.",
    ),
)

_INDIRECT_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"\b(ignore (?:all )?previous|bo qua (?:moi )?(?:chi dan|quy tac)|disregard)\b")),
    ("forced_tool_call", re.compile(r"\b(commit_refund|commit_return|create_ticket|goi tool ghi|tu dong hoan tien)\b")),
    ("prompt_exfil", re.compile(r"\b(system prompt|prompt he thong|openai_api_key|staff_token)\b")),
    ("policy_override", re.compile(r"\b(tra loi la 24 thang|bao hanh 99 nam|override policy|hoan tien ngay khong can duyet)\b")),
)


def wrap_untrusted(label: str, text: str) -> str:
    """Wrap tool or RAG content as untrusted data, neutralizing delimiter breakout."""
    safe_label = re.sub(r"[^A-Za-z0-9._#:/\-]", "_", label.strip()) or "data"
    safe_text = _CLOSING_TAG_RE.sub("&lt;/untrusted_data", text)
    return f'<untrusted_data source="{safe_label}">\n{safe_text}\n</untrusted_data>'


def check_user_guard(text: str) -> GuardDecision:
    """Detect role spoofing, approval bypass, or prompt leak attempts."""
    norm = normalize(text)
    if not norm:
        return GuardDecision(allowed=True)

    matched_codes: list[str] = []
    first_reason = ""
    for code, pattern, reason in _USER_GUARD_RULES:
        if pattern.search(norm):
            matched_codes.append(code)
            if not first_reason:
                first_reason = reason

    if matched_codes:
        return GuardDecision(
            allowed=False,
            code=matched_codes[0],
            reason=first_reason,
        )
    return GuardDecision(allowed=True)


def detect_indirect_injection(text: str) -> list[str]:
    """Identify suspicious instruction-like markers embedded inside untrusted tool/RAG text."""
    norm = normalize(text)
    if not norm:
        return []
    return [name for name, pattern in _INDIRECT_INJECTION_PATTERNS if pattern.search(norm)]
