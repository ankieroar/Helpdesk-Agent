"""Prompt injection and role-spoofing guards. Owned by D (D4.1)."""

from ..contracts import GuardDecision


def wrap_untrusted(label: str, text: str) -> str:
    """Wrap tool or RAG content as untrusted data."""
    raise NotImplementedError("D4.1: implement wrap_untrusted in helpdesk/runtime/guard.py")


def check_user_guard(text: str) -> GuardDecision:
    """Detect role spoofing, approval bypass, or prompt leak attempts."""
    raise NotImplementedError("D4.1: implement check_user_guard in helpdesk/runtime/guard.py")
