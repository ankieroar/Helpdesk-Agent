"""Comprehensive LangGraph HITL workflow tests (B4.1).

Covers:
1. Approve/reject x exchange/refund (4 cases)
2. Pause in one Python process and resume in a SEPARATE subprocess
3. Calling decide('approve') twice writes exactly 1 ledger entry
4. Mid-flight data mutation (price/stock changed) triggers needs_review with 0 ledger writes
5. Staff reply() never approves or commits a transaction
6. Commit callback goes through injected execute() gate (blocks when gate returns FORBIDDEN)
"""

from __future__ import annotations

import json
from pathlib import Path
import pickle
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from langgraph.checkpoint.base import BaseCheckpointSaver, CheckpointTuple, get_checkpoint_id

from helpdesk.store import SQLiteTicketStore, open_db, reset_demo_db
from helpdesk.workflow.service import make_default_service

ROOT = Path(__file__).resolve().parents[2]

REFUND_PROPOSAL_TM1003 = {
    "action": "refund",
    "order_id": "TM1003",
    "sku": "LT02",
    "amount_vnd": 12_990_000,
    "reason": "Lỗi phần cứng màn hình, LT02 hết hàng nên hoàn theo giá mua.",
    "citation_ids": ["returns#1", "refunds#1"],
}

EXCHANGE_PROPOSAL_TM1015 = {
    "action": "exchange",
    "order_id": "TM1015",
    "sku": "LT01",
    "amount_vnd": 15_990_000,
    "reason": "Lỗi phần cứng trong 7 ngày, LT01 còn hàng nên đổi cùng SKU.",
    "citation_ids": ["returns#1"],
}


class _TestSQLiteSaver(BaseCheckpointSaver):
    """Minimal SQLite-backed BaseCheckpointSaver used only when langgraph-checkpoint-sqlite
    is not installed in the current Python environment (e.g., Python 3.15 offline run)."""

    def __init__(self, path: str | Path):
        super().__init__()
        self.path = str(path)
        with open_db(self.path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS test_checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL,
                    checkpoint_id TEXT NOT NULL,
                    parent_checkpoint_id TEXT,
                    checkpoint BLOB NOT NULL,
                    metadata BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS test_writes (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL,
                    checkpoint_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    value BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                )
                """
            )

    def get_tuple(self, config):
        thread_id = config["configurable"]["thread_id"]
        ns = config["configurable"].get("checkpoint_ns", "")
        cid = get_checkpoint_id(config)
        with open_db(self.path) as conn:
            if cid:
                row = conn.execute(
                    """SELECT checkpoint_id, parent_checkpoint_id, checkpoint, metadata
                       FROM test_checkpoints WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?""",
                    (thread_id, ns, cid),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT checkpoint_id, parent_checkpoint_id, checkpoint, metadata
                       FROM test_checkpoints WHERE thread_id=? AND checkpoint_ns=?
                       ORDER BY checkpoint_id DESC LIMIT 1""",
                    (thread_id, ns),
                ).fetchone()
            if row is None:
                return None
            ckpt_id, parent_id, ckpt_blob, meta_blob = row
            writes = conn.execute(
                """SELECT task_id, channel, value FROM test_writes
                   WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? ORDER BY task_id, idx""",
                (thread_id, ns, ckpt_id),
            ).fetchall()
        cfg = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": ckpt_id}}
        parent_cfg = (
            {"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": parent_id}}
            if parent_id
            else None
        )
        return CheckpointTuple(
            config=cfg,
            checkpoint=pickle.loads(ckpt_blob),
            metadata=pickle.loads(meta_blob),
            parent_config=parent_cfg,
            pending_writes=[(t, ch, pickle.loads(val)) for t, ch, val in writes],
        )

    def list(self, config, *, filter=None, before=None, limit=None):
        tup = self.get_tuple(config) if config else None
        if tup is not None:
            yield tup

    def put(self, config, checkpoint, metadata, new_versions):
        thread_id = config["configurable"]["thread_id"]
        ns = config["configurable"].get("checkpoint_ns", "")
        cid = checkpoint["id"]
        parent_id = config["configurable"].get("checkpoint_id")
        with open_db(self.path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO test_checkpoints
                   (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, checkpoint, metadata)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (thread_id, ns, cid, parent_id, pickle.dumps(checkpoint), pickle.dumps(metadata)),
            )
        return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ns, "checkpoint_id": cid}}

    def put_writes(self, config, writes, task_id, task_path=""):
        thread_id = config["configurable"]["thread_id"]
        ns = config["configurable"].get("checkpoint_ns", "")
        cid = config["configurable"]["checkpoint_id"]
        with open_db(self.path) as conn:
            for idx, (channel, value) in enumerate(writes):
                conn.execute(
                    """INSERT OR REPLACE INTO test_writes
                       (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, value)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (thread_id, ns, cid, task_id, idx, channel, pickle.dumps(value)),
                )


def _make_checkpointer(cp_path: Path):
    try:
        from helpdesk.workflow.graph import make_sqlite_checkpointer

        return make_sqlite_checkpointer(cp_path)
    except RuntimeError:
        return _TestSQLiteSaver(cp_path)


class WorkflowContractAndHITLTests(unittest.TestCase):
    def setUp(self):
        self._checkpointers = []
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "demo.sqlite3"
        self.cp_db = Path(self.tmp.name) / "checkpoints.sqlite3"
        reset_demo_db(self.db)
        self.store = SQLiteTicketStore(self.db)
        self.gate_calls = []

    def tearDown(self):
        for cp in self._checkpointers:    # đóng kết nối trước khi xóa thư mục tạm
            conn = getattr(cp, "conn", None)
            if conn is not None:
                conn.close()
        self.tmp.cleanup()

    def _service(self, *, execute_fn=None):
        def default_gate(tool_name, args, ctx):
            self.gate_calls.append((tool_name, args, ctx))
            if ctx.get("role") != "workflow" or not ctx.get("approved_by"):
                return {"ok": False, "error": "FORBIDDEN"}
            return {"ok": True}

        checkpointer = _make_checkpointer(self.cp_db)
        self._checkpointers.append(checkpointer)
        return make_default_service(
            self.db,
            self.cp_db,
            checkpointer = checkpointer,
            execute_fn=execute_fn or default_gate,
        )

    def test_commit_not_exposed_as_chat_tool(self):
        import helpdesk.tools as tools

        self.assertFalse(hasattr(tools, "commit_refund"))
        self.assertFalse(hasattr(tools, "commit_return"))

    def test_refund_approve_writes_exactly_one_ledger_and_idempotent_decide(self):
        svc = self._service()
        started = svc.start(REFUND_PROPOSAL_TM1003)
        self.assertTrue(started["ok"])
        self.assertTrue(started["interrupted"])
        self.assertEqual(started["status"], "pending_approval")
        self.assertEqual(self.store.count_ledger(), 0)

        tid = started["ticket_id"]
        approved = svc.decide(tid, "approve", staff="NV01", note="OK hoàn tiền")
        self.assertTrue(approved["ok"])
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(self.store.count_ledger(tid), 1)
        self.assertEqual(len(self.gate_calls), 1)
        self.assertEqual(self.gate_calls[0][0], "commit_refund")
        self.assertEqual(self.gate_calls[0][2]["approved_by"], "NV01")

        # Calling decide again must NOT create a second ledger row
        again = svc.decide(tid, "approve", staff="NV01")
        self.assertTrue(again["ok"])
        self.assertTrue(again["duplicate"])
        self.assertEqual(self.store.count_ledger(tid), 1)

    def test_refund_reject_writes_nothing(self):
        svc = self._service()
        started = svc.start(REFUND_PROPOSAL_TM1003)
        tid = started["ticket_id"]
        rejected = svc.decide(tid, "reject", staff="NV01", note="Không lỗi phần cứng")
        self.assertTrue(rejected["ok"])
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(self.store.count_ledger(), 0)
        self.assertEqual(len(self.gate_calls), 0)

        # Locked after reject
        retry = svc.decide(tid, "approve", staff="NV01")
        self.assertFalse(retry["ok"])
        self.assertEqual(retry["error"], "TICKET_ALREADY_DECIDED")
        self.assertEqual(self.store.count_ledger(), 0)

    def test_exchange_approve_decrements_stock_and_writes_ledger(self):
        with open_db(self.db) as conn:
            before_qty = conn.execute("SELECT quantity FROM stock WHERE sku='LT01'").fetchone()["quantity"]
        svc = self._service()
        started = svc.start(EXCHANGE_PROPOSAL_TM1015)
        res = svc.decide(started["ticket_id"], "approve", staff="NV02")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "approved")
        self.assertEqual(self.store.count_ledger(), 1)
        with open_db(self.db) as conn:
            after_qty = conn.execute("SELECT quantity FROM stock WHERE sku='LT01'").fetchone()["quantity"]
        self.assertEqual(after_qty, before_qty - 1)

    def test_exchange_reject_keeps_stock_and_ledger_unchanged(self):
        with open_db(self.db) as conn:
            before_qty = conn.execute("SELECT quantity FROM stock WHERE sku='LT01'").fetchone()["quantity"]
        svc = self._service()
        started = svc.start(EXCHANGE_PROPOSAL_TM1015)
        res = svc.decide(started["ticket_id"], "reject", staff="NV02", note="Hết hạn kiểm tra")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "rejected")
        self.assertEqual(self.store.count_ledger(), 0)
        with open_db(self.db) as conn:
            after_qty = conn.execute("SELECT quantity FROM stock WHERE sku='LT01'").fetchone()["quantity"]
        self.assertEqual(after_qty, before_qty)

    def test_data_changed_mid_flight_triggers_needs_review(self):
        svc = self._service()
        started = svc.start(EXCHANGE_PROPOSAL_TM1015)
        # Mutate LT01 stock to 0 while ticket waits for staff approval
        with open_db(self.db) as conn:
            conn.execute("UPDATE stock SET quantity = 0 WHERE sku = 'LT01'")
        res = svc.decide(started["ticket_id"], "approve", staff="NV02")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "needs_review")
        self.assertEqual(res["error"], "OUT_OF_STOCK_CHANGED")
        self.assertEqual(self.store.count_ledger(), 0)

    def test_reply_never_approves_or_commits(self):
        svc = self._service()
        started = svc.start(REFUND_PROPOSAL_TM1003)
        tid = started["ticket_id"]
        replied = svc.reply(tid, "Đã nhận thông tin, sẽ phản hồi sớm.", staff="NV01")
        self.assertEqual(replied["status"], "pending_approval")
        self.assertEqual(replied["staff_reply"], "Đã nhận thông tin, sẽ phản hồi sớm.")
        self.assertEqual(self.store.count_ledger(), 0)

    def test_gate_rejection_blocks_commit(self):
        def deny_gate(tool_name, args, ctx):
            return {"ok": False, "error": "FORBIDDEN_BY_GATE"}

        svc = self._service(execute_fn=deny_gate)
        started = svc.start(REFUND_PROPOSAL_TM1003)
        res = svc.decide(started["ticket_id"], "approve", staff="NV01")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "needs_review")
        self.assertEqual(self.store.count_ledger(), 0)

    def test_cross_process_interrupt_and_resume(self):
        # Process 1: start workflow and exit while paused at interrupt()
        p1_code = (
            "import json, sys; "
            f"sys.path.insert(0, {str(ROOT)!r}); "
            "from pathlib import Path; "
            "from tests.tools.test_workflow import _make_checkpointer, REFUND_PROPOSAL_TM1003; "
            "from helpdesk.workflow.service import make_default_service; "
            f"svc = make_default_service(Path({str(self.db)!r}), Path({str(self.cp_db)!r}), checkpointer=_make_checkpointer(Path({str(self.cp_db)!r}))); "
            "out = svc.start(REFUND_PROPOSAL_TM1003); "
            "print(json.dumps(out, ensure_ascii=False))"
        )
        r1 = subprocess.run([sys.executable, "-X", "utf8", "-c", p1_code], capture_output=True, text=True, check=True)
        start_out = json.loads(r1.stdout.strip().splitlines()[-1])
        self.assertEqual(start_out["status"], "pending_approval")
        self.assertEqual(self.store.count_ledger(), 0)
        tid = start_out["ticket_id"]

        # Process 2: brand new interpreter resumes from SQLite checkpoint & commits once
        p2_code = (
            "import json, sys; "
            f"sys.path.insert(0, {str(ROOT)!r}); "
            "from pathlib import Path; "
            "from tests.tools.test_workflow import _make_checkpointer; "
            "from helpdesk.workflow.service import make_default_service; "
            f"svc = make_default_service(Path({str(self.db)!r}), Path({str(self.cp_db)!r}), checkpointer=_make_checkpointer(Path({str(self.cp_db)!r}))); "
            f"out = svc.decide({tid!r}, 'approve', staff='NV-SUBPROC', note='Resumed OK'); "
            "print(json.dumps(out, ensure_ascii=False))"
        )
        r2 = subprocess.run([sys.executable, "-X", "utf8", "-c", p2_code], capture_output=True, text=True, check=True)
        decide_out = json.loads(r2.stdout.strip().splitlines()[-1])
        self.assertTrue(decide_out["ok"])
        self.assertEqual(decide_out["status"], "approved")
        self.assertEqual(self.store.count_ledger(tid), 1)


if __name__ == "__main__":
    unittest.main()
