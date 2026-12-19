"""JSONL trace and audit logger with PII/secret redaction. Owned by D (D2.1)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from ..config import VAR_DIR
from ..schemas import PHONE_PATTERN

DEFAULT_RUNS_DIR = VAR_DIR / "runs"

_SENSITIVE_KEYS: frozenset[str] = frozenset({
    "api_key",
    "apikey",
    "openai_api_key",
    "openrouter_api_key",
    "fitai_api_key",
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x_api_key",
    "staff_token",
    "x-staff-token",
    "x_staff_token",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "password",
    "passwd",
    "private_key",
})

_PHONE_RE = re.compile(
    rf"(?<!\d)(?:\+84[\s.\-]?\d{{9}}|{PHONE_PATTERN}|0\d{{2,3}}[\s.\-]\d{{3}}[\s.\-]\d{{3,4}})(?!\d)"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._\-+/=]{6,}")
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")
_ENV_SECRET_RE = re.compile(
    r"(?i)\b(OPENAI_API_KEY|OPENROUTER_API_KEY|FITAI_API_KEY|STAFF_TOKEN|API_KEY)\s*=\s*[^\s\"']+"
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _redact_string(text: str) -> str:
    out = _PHONE_RE.sub("[REDACTED_PHONE]", text)
    out = _BEARER_RE.sub(r"\1[REDACTED_SECRET]", out)
    out = _SK_KEY_RE.sub("[REDACTED_SECRET]", out)
    out = _ENV_SECRET_RE.sub(r"\1=[REDACTED_SECRET]", out)
    return out


def redact(payload: Any) -> Any:
    """Mask phone numbers and remove secrets/auth headers before logging (deep copy)."""
    if isinstance(payload, str):
        return _redact_string(payload)
    if isinstance(payload, dict):
        cleaned: dict[str, Any] = {}
        for key, value in payload.items():
            key_str = str(key)
            norm_key = key_str.strip().lower()
            if norm_key in _SENSITIVE_KEYS:
                cleaned[key_str] = "[REDACTED]"
            elif norm_key == "headers" and isinstance(value, dict):
                cleaned[key_str] = {
                    str(hk): (
                        "[REDACTED]"
                        if str(hk).strip().lower() in _SENSITIVE_KEYS
                        or "auth" in str(hk).strip().lower()
                        or "token" in str(hk).strip().lower()
                        or "key" in str(hk).strip().lower()
                        else redact(hv)
                    )
                    for hk, hv in value.items()
                }
            else:
                cleaned[key_str] = redact(value)
        return cleaned
    if isinstance(payload, list):
        return [redact(item) for item in payload]
    if isinstance(payload, tuple):
        return [redact(item) for item in payload]
    return payload


def summarize_result(data: Any, max_chars: int = 240) -> str:
    """Create a concise redacted summary string for audit entries."""
    safe = redact(data)
    text = safe if isinstance(safe, str) else json.dumps(safe, ensure_ascii=False, default=str)
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3] + "..."


class AuditLogger:
    """Write run trace.jsonl and tool audit.jsonl entries keyed by run_id."""

    def __init__(self, runs_dir: Path | None = None) -> None:
        self.runs_dir = Path(runs_dir) if runs_dir is not None else DEFAULT_RUNS_DIR

    def run_dir(self, run_id: str) -> Path:
        safe_id = re.sub(r"[^A-Za-z0-9._\-]", "_", run_id.strip()) or "unknown"
        target = self.runs_dir / safe_id
        target.mkdir(parents=True, exist_ok=True)
        return target

    def trace_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "trace.jsonl"

    def audit_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "audit.jsonl"

    def _append_jsonl(self, path: Path, entry: dict[str, Any]) -> None:
        line = json.dumps(redact(entry), ensure_ascii=False, default=str)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def log_trace(self, run_id: str, event: dict[str, Any]) -> None:
        entry: dict[str, Any] = {
            "run_id": run_id,
            "ts": event.get("ts") or _utc_now_iso(),
            **event,
        }
        entry["run_id"] = run_id
        self._append_jsonl(self.trace_path(run_id), entry)

    def log_audit(self, run_id: str, record: dict[str, Any]) -> None:
        entry: dict[str, Any] = {
            "run_id": run_id,
            "ts": record.get("ts") or _utc_now_iso(),
            "call_id": record.get("call_id") or f"call-{uuid4().hex[:8]}",
            "tool": record.get("tool"),
            "args": record.get("args", {}),
            "ok": record.get("ok"),
            "result_summary": record.get("result_summary"),
            "decision": record.get("decision") or ("allowed" if record.get("ok") else "blocked"),
            "approved_by": record.get("approved_by"),
            "reason": record.get("reason") or record.get("error"),
        }
        for key, value in record.items():
            if key not in entry:
                entry[key] = value
        self._append_jsonl(self.audit_path(run_id), entry)

    def read_trace(self, run_id: str) -> list[dict[str, Any]]:
        path = self.trace_path(run_id)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def read_audit(self, run_id: str) -> list[dict[str, Any]]:
        path = self.audit_path(run_id)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
