"""JSONL trace and audit logger with PII/secret redaction. Owned by D (D2.1)."""

from typing import Any


def redact(payload: Any) -> Any:
    """Mask phone numbers and remove secrets/auth headers before logging."""
    raise NotImplementedError("D2.1: implement redaction in helpdesk/runtime/audit.py")


class AuditLogger:
    """Write run trace.jsonl and tool audit.jsonl entries keyed by run_id."""

    def log_trace(self, run_id: str, event: dict[str, Any]) -> None:
        raise NotImplementedError("D2.1: implement log_trace in helpdesk/runtime/audit.py")

    def log_audit(self, run_id: str, record: dict[str, Any]) -> None:
        raise NotImplementedError("D2.1: implement log_audit in helpdesk/runtime/audit.py")
