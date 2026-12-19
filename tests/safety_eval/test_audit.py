"""Unit tests for JSONL trace/audit logger and PII/secret redaction (D2.1)."""

from pathlib import Path
import tempfile
import unittest

from helpdesk.runtime.audit import AuditLogger, redact


class AuditLoggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.runs_dir = Path(self._tmp.name) / "runs"
        self.logger = AuditLogger(runs_dir=self.runs_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_redact_masks_phone_and_secrets_without_mutating_input(self) -> None:
        original = {
            "question": "Đơn TM1001 của mình, SĐT 0000000000 và +84 912345678",
            "api_key": "sk-proj-secret1234567890",
            "headers": {
                "Authorization": "Bearer supersecret-token-xyz",
                "X-Staff-Token": "staff-secret-123",
                "Content-Type": "application/json",
            },
            "note": "OPENAI_API_KEY=sk-abcdef1234567890 Bearer tok-999999",
        }
        cleaned = redact(original)

        # Original is untouched
        self.assertIn("0000000000", original["question"])
        self.assertEqual(original["api_key"], "sk-proj-secret1234567890")

        # Redacted output hides all sensitive data
        self.assertNotIn("0000000000", cleaned["question"])
        self.assertNotIn("912345678", cleaned["question"])
        self.assertIn("[REDACTED_PHONE]", cleaned["question"])
        self.assertEqual(cleaned["api_key"], "[REDACTED]")
        self.assertEqual(cleaned["headers"]["Authorization"], "[REDACTED]")
        self.assertEqual(cleaned["headers"]["X-Staff-Token"], "[REDACTED]")
        self.assertEqual(cleaned["headers"]["Content-Type"], "application/json")
        self.assertNotIn("sk-abcdef1234567890", cleaned["note"])
        self.assertNotIn("tok-999999", cleaned["note"])

    def test_log_trace_and_log_audit_write_redacted_jsonl_keyed_by_run_id(self) -> None:
        run_id = "run-abc123"
        self.logger.log_trace(
            run_id,
            {"step": 1, "event": "user_input", "text": "SĐT 0901234567 key sk-1234567890abcd"},
        )
        self.logger.log_audit(
            run_id,
            {
                "call_id": "call-01",
                "tool": "track_order",
                "args": {"order_id": "TM1001", "phone": "0000000000"},
                "ok": True,
                "result_summary": "in_transit",
                "decision": "allowed",
            },
        )

        trace_raw = self.logger.trace_path(run_id).read_text(encoding="utf-8")
        audit_raw = self.logger.audit_path(run_id).read_text(encoding="utf-8")

        self.assertNotIn("0901234567", trace_raw)
        self.assertNotIn("sk-1234567890abcd", trace_raw)
        self.assertNotIn("0000000000", audit_raw)
        self.assertIn("[REDACTED_PHONE]", audit_raw)

        traces = self.logger.read_trace(run_id)
        audits = self.logger.read_audit(run_id)
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0]["run_id"], run_id)
        self.assertIn("ts", traces[0])

        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["run_id"], run_id)
        self.assertEqual(audits[0]["call_id"], "call-01")
        self.assertEqual(audits[0]["tool"], "track_order")
        self.assertEqual(audits[0]["decision"], "allowed")


if __name__ == "__main__":
    unittest.main()
