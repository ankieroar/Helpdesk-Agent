"""Skill activation and SKILL.md loader. Owned by C (C3.1)."""

import re

from .config import SKILLS_DIR
from .utterance import normalize

_SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ORDER_CODE = re.compile(r"\btm\d{4}\b")
_ASKING_ONLY_MARKERS = (
    "trong bao lau",
    "dieu kien",
    "chinh sach",
    "co can",
    "khi nao duoc",
    "nhu the nao",
    "the nao",
    "la gi",
)
_EXPLICIT_REQUEST_MARKERS = (
    "muon doi",
    "xin doi",
    "doi giup",
    "muon tra",
    "xin tra",
    "muon hoan",
    "xin hoan",
    "hoan giup",
    "hoan tien giup",
    "yeu cau doi",
    "yeu cau hoan",
    "lap phieu",
)
_ACTION_INTENTS = {"return_request", "refund_request"}


def should_load(intent: str, text: str) -> bool:
    """Return True only when the customer asks to actually return/exchange/refund.

    A question that only asks about conditions or deadlines (for example
    "Đổi máy trong bao lâu, có cần xác nhận lỗi không?" or "Máy bị lỗi thì đổi
    trong bao lâu?") stays on the cited policy branch so no ticket is created.
    """
    if intent not in _ACTION_INTENTS:
        return False
    norm = normalize(text)
    has_order_or_explicit_request = bool(_ORDER_CODE.search(norm)) or any(
        marker in norm for marker in _EXPLICIT_REQUEST_MARKERS
    )
    if has_order_or_explicit_request:
        return True
    asking_only = any(marker in norm for marker in _ASKING_ONLY_MARKERS)
    return not asking_only


def load_skill(name: str = "returns") -> str:
    """Load the Markdown body of skills/<name>/SKILL.md."""
    if not _SKILL_NAME.fullmatch(name):
        raise ValueError(f"Tên skill không hợp lệ: {name!r}")
    path = SKILLS_DIR / name / "SKILL.md"
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy skill {name}: {path}")
    return path.read_text(encoding="utf-8")
