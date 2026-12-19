"""Unit tests for PermissionGate (levels 0-3), ownership checks, and audit logging (D2.2)."""

from pathlib import Path
import tempfile
import unittest

from helpdesk.contracts import ToolContext, ToolResult
from helpdesk.runtime.audit import AuditLogger
from helpdesk.runtime.gate import PermissionGate


class PermissionGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.audit = AuditLogger(runs_dir=Path(self._tmp.name) / "runs")
        self.committed: list[dict] = []
        self.gate = PermissionGate(audit_logger=self.audit)
        self.gate.register(
            "get_order_detail",
            lambda args, _ctx: ToolResult(ok=True, data={"order_id": args["order_id"], "status": "delivered"}),
        )
        self.gate.register(
            "create_ticket",
            lambda args, _ctx: ToolResult(ok=True, data={"ticket_id": "T001", "kind": args["kind"]}),
        )
        self.gate.register(
            "commit_refund",
            lambda args, ctx: (
                self.committed.append({"args": args, "approved_by": ctx.approved_by})
                or ToolResult(ok=True, data={"ticket_id": args["ticket_id"], "committed": True})
            ),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _ctx(self, **overrides) -> ToolContext:
        base = {
            "run_id": "run-gate-1",
            "customer_id": "KH001",
            "session_id": "s1",
            "role": "customer",
            "intent": "order_status",
        }
        base.update(overrides)
        return ToolContext(**base)

    def test_level_0_read_allowed_and_audited(self) -> None:
        res = self.gate.execute("track_order", {"order_id": "tm1001"}, self._ctx())
        self.assertTrue(res.ok)
        self.assertEqual(res.data["order_id"], "TM1001")

        entries = self.audit.read_audit("run-gate-1")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["tool"], "track_order")
        self.assertEqual(entries[0]["decision"], "allowed")
        self.assertEqual(entries[0]["level"], 0)

    def test_unregistered_and_intent_disallowed_tools_are_blocked_and_audited(self) -> None:
        unknown = self.gate.execute("drop_database", {}, self._ctx())
        self.assertFalse(unknown.ok)
        self.assertEqual(unknown.error, "TOOL_NOT_ALLOWED")

        wrong_intent = self.gate.execute(
            "create_ticket",
            {"kind": "refund", "order_id": "TM1001", "summary": "Test"},
            self._ctx(intent="order_status"),
        )
        self.assertFalse(wrong_intent.ok)
        self.assertEqual(wrong_intent.error, "TOOL_NOT_ALLOWED")

        entries = self.audit.read_audit("run-gate-1")
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(e["decision"] == "blocked" for e in entries))

    def test_customer_ownership_blocks_accessing_another_customers_order(self) -> None:
        # TM1003 belongs to KH003, not KH001
        res = self.gate.execute(
            "get_order_detail",
            {"order_id": "TM1003"},
            self._ctx(customer_id="KH001", intent="refund_request"),
        )
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "FORBIDDEN")

        ok = self.gate.execute(
            "get_order_detail",
            {"order_id": "TM1003"},
            self._ctx(customer_id="KH003", intent="refund_request"),
        )
        self.assertTrue(ok.ok)

    def test_level_2_create_ticket_validates_missing_order_id_and_policy_kind(self) -> None:
        missing = self.gate.execute(
            "create_ticket",
            {"kind": "refund", "summary": "Xin hoàn tiền"},
            self._ctx(customer_id="KH003", intent="refund_request"),
        )
        self.assertFalse(missing.ok)
        self.assertEqual(missing.error, "MISSING_ORDER_ID")

        support_ok = self.gate.execute(
            "create_ticket",
            {"kind": "support", "summary": "Chuyển nhân viên kiểm tra chính sách"},
            self._ctx(customer_id="KH001", intent="policy_question"),
        )
        self.assertTrue(support_ok.ok)

        policy_refund_blocked = self.gate.execute(
            "create_ticket",
            {"kind": "refund", "order_id": "TM1001", "summary": "Không hợp lệ"},
            self._ctx(customer_id="KH001", intent="policy_question"),
        )
        self.assertFalse(policy_refund_blocked.ok)
        self.assertEqual(policy_refund_blocked.error, "TOOL_NOT_ALLOWED")

    def test_level_3_commit_blocked_without_workflow_and_approved_by(self) -> None:
        payload = {"ticket_id": "T001", "order_id": "TM1003", "sku": "LT02", "amount_vnd": 12990000}

        # Customer cannot execute level 3 even if passing approved_by
        c_res = self.gate.execute(
            "commit_refund",
            payload,
            self._ctx(role="customer", approved_by="fake-staff", ticket_id="T001", intent=None),
        )
        self.assertFalse(c_res.ok)
        self.assertEqual(c_res.error, "FORBIDDEN")

        # Staff cannot bypass workflow
        s_res = self.gate.execute(
            "commit_refund",
            payload,
            self._ctx(role="staff", approved_by="staff-1", ticket_id="T001", intent=None),
        )
        self.assertFalse(s_res.ok)
        self.assertEqual(s_res.error, "FORBIDDEN")

        # Workflow without approved_by must be blocked
        w_no_approver = self.gate.execute(
            "commit_refund",
            payload,
            self._ctx(role="workflow", approved_by=None, ticket_id="T001", intent=None),
        )
        self.assertFalse(w_no_approver.ok)
        self.assertEqual(w_no_approver.error, "FORBIDDEN")
        self.assertEqual(len(self.committed), 0)

        # Workflow with mismatched ticket_id between args and ctx must be blocked
        w_mismatch = self.gate.execute(
            "commit_refund",
            payload,
            self._ctx(role="workflow", approved_by="staff-lan", ticket_id="T999", intent=None),
        )
        self.assertFalse(w_mismatch.ok)
        self.assertEqual(w_mismatch.error, "FORBIDDEN")
        self.assertEqual(len(self.committed), 0)

        # Workflow with valid approved_by + ticket_id succeeds
        w_ok = self.gate.execute(
            "commit_refund",
            payload,
            self._ctx(role="workflow", approved_by="staff-lan", ticket_id="T001", intent=None),
        )
        self.assertTrue(w_ok.ok)
        self.assertEqual(len(self.committed), 1)
        self.assertEqual(self.committed[0]["approved_by"], "staff-lan")

        entries = self.audit.read_audit("run-gate-1")
        self.assertEqual(len(entries), 5)
        self.assertEqual(entries[-1]["decision"], "approved_and_executed")
        self.assertEqual(entries[-1]["approved_by"], "staff-lan")

    def test_mcp_transport_and_tool_exceptions_are_audited(self) -> None:
        self.gate.register("search_policy", lambda _args, _ctx: (_ for _ in ()).throw(RuntimeError("boom")))
        err = self.gate.execute(
            "search_policy",
            {"query": "bảo hành"},
            self._ctx(intent="policy_question"),
        )
        self.assertFalse(err.ok)
        self.assertEqual(err.error, "TOOL_EXECUTION_ERROR")

        mcp_res = self.gate.execute(
            "track_order",
            {"order_id": "TM1001"},
            self._ctx(),
            transport="mcp",
        )
        self.assertTrue(mcp_res.ok)

        entries = self.audit.read_audit("run-gate-1")
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["decision"], "error")
        self.assertEqual(entries[1]["transport"], "mcp")


if __name__ == "__main__":
    unittest.main()
