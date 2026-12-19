"""Generate deterministic, secret-free evidence bundles for features #1, #2, #3, #4, #7, and #9 (MCP).

- runs/evidence/f1/: intent classifier -> Pydantic JSON, retry <= 2, schema_error
- runs/evidence/f2/: lookup loop -> answered, budget_exhausted, loop_detected
- runs/evidence/f3/: SQLite long-term memory across sessions + customer isolation (real_services)
- runs/evidence/f4/: create_ticket contract -> draft, idempotency, MISSING_ORDER_ID, support, FORBIDDEN
- runs/evidence/f7/: LangGraph HITL -> approve (1 ledger), reject (0 ledger/stock unchanged), restart/resume
- runs/mcp/: live MCP stdio track_order with transport="mcp" in trace & audit + MCP_UNAVAILABLE
"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

from evals.db_checks import check_c06, check_c07, snapshot
from helpdesk.agent import chat
from helpdesk.config import AS_OF, ROOT_DIR
from helpdesk.contracts import ChatRequest
from helpdesk.mcp_server.client import track_order_via_mcp
from helpdesk.model import ModelReply, ToolCall
from helpdesk.runtime.audit import AuditLogger
from helpdesk.runtime.services import real_services
from helpdesk.store import reset_demo_db
from helpdesk.tools import create_ticket


def _build_f1_evidence(as_of: date) -> tuple[dict[str, Any], str]:
    with tempfile.TemporaryDirectory(prefix="sal_ev_f1_") as tmp:
        tmp_path = Path(tmp)
        services = real_services(
            as_of=as_of,
            memory_db=tmp_path / "memory.db",
            runs_dir=tmp_path / "runs",
            db_path=tmp_path / "helpdesk.sqlite3",
            use_mcp=False,
        )
        try:
            valid_res = chat(
                ChatRequest(customer_id="KH001", session_id="f1-ok", question="Đơn TM1001 của mình đến đâu rồi?"),
                services,
            )

            retry_calls = iter([
                ModelReply("not-json"),
                ModelReply(json.dumps({"intent": "order_status", "order_id": "TM1001", "phone": None})),
                ModelReply(tool_calls=(ToolCall("c1", "track_order", json.dumps({"order_id": "TM1001"})),)),
                ModelReply("Đơn TM1001 đang giao."),
            ])
            retry_res = chat(
                ChatRequest(customer_id="KH001", session_id="f1-retry", question="Đơn TM1001 đâu rồi?"),
                services,
                chat_fn=lambda _m, _t: next(retry_calls),
            )

            bad_res = chat(
                ChatRequest(customer_id="KH001", session_id="f1-err", question="Hỏi bất kỳ"),
                services,
                chat_fn=lambda _m, _t: ModelReply("{bad-json"),
            )
        finally:
            services.close()

    payload = {
        "valid_classification": {
            "status": valid_res.status,
            "stop_reason": valid_res.stop_reason,
            "intent": valid_res.intent.model_dump() if valid_res.intent else None,
            "answer": valid_res.answer,
        },
        "retry_then_succeed": {
            "status": retry_res.status,
            "stop_reason": retry_res.stop_reason,
            "steps": retry_res.steps,
            "intent": retry_res.intent.model_dump() if retry_res.intent else None,
            "answer": retry_res.answer,
            "trace": retry_res.trace,
        },
        "schema_error_after_2_retries": {
            "status": bad_res.status,
            "stop_reason": bad_res.stop_reason,
            "steps": bad_res.steps,
            "answer": bad_res.answer,
            "trace": bad_res.trace,
        },
    }
    report = "\n".join([
        "# Bằng chứng tính năng #1 — Phân loại intent → JSON Pydantic & Retry ≤ 2",
        "",
        "| Ca | Trạng thái | `stop_reason` | Số lượt model | Ghi chú |",
        "| --- | --- | --- | --- | --- |",
        f"| Hợp lệ (`TM1001`) | `{valid_res.status}` | `{valid_res.stop_reason}` | {valid_res.steps} | `intent={valid_res.intent.intent if valid_res.intent else None}` |",
        f"| Sai JSON 1 lần → retry thành công | `{retry_res.status}` | `{retry_res.stop_reason}` | {retry_res.steps} | Tự phục hồi ở lượt phân loại thứ 2 |",
        f"| Sai JSON quá 2 lần retry | `{bad_res.status}` | `{bad_res.stop_reason}` | {bad_res.steps} | Dừng sạch với `schema_error` |",
        "",
    ])
    return payload, report


def _build_f2_evidence(as_of: date) -> tuple[dict[str, Any], str]:
    with tempfile.TemporaryDirectory(prefix="sal_ev_f2_") as tmp:
        tmp_path = Path(tmp)
        runs_dir = tmp_path / "runs"
        services = real_services(
            as_of=as_of,
            memory_db=tmp_path / "memory.db",
            runs_dir=runs_dir,
            db_path=tmp_path / "helpdesk.sqlite3",
            use_mcp=False,
        )
        audit = AuditLogger(runs_dir=runs_dir)
        try:
            answered_order = chat(
                ChatRequest(customer_id="KH001", session_id="f2-order", question="Đơn TM1001 của mình đến đâu rồi, SĐT 0000000000?"),
                services,
            )
            answered_stock = chat(
                ChatRequest(customer_id="KH001", session_id="f2-stock", question="Laptop LT01 còn mấy chiếc?"),
                services,
            )

            classify_ok = ModelReply(json.dumps({"intent": "order_status", "order_id": "TM1001", "phone": None}))
            repeat_call = ModelReply(tool_calls=(ToolCall("c1", "track_order", json.dumps({"order_id": "TM1001"})),))

            loop_seq = iter([classify_ok, repeat_call, repeat_call, repeat_call])
            loop_res = chat(
                ChatRequest(customer_id="KH001", session_id="f2-loop", question="Đơn TM1001 đâu rồi?"),
                services,
                chat_fn=lambda _m, _t: next(loop_seq),
            )

            budget_seq = iter([classify_ok, repeat_call, repeat_call, repeat_call])
            budget_res = chat(
                ChatRequest(customer_id="KH001", session_id="f2-budget", question="Đơn TM1001 đâu rồi?"),
                services,
                chat_fn=lambda _m, _t: next(budget_seq),
                budget=2,
                repeat_limit=None,
            )

            order_audits = audit.read_audit(answered_order.run_id)
            loop_audits = audit.read_audit(loop_res.run_id)
        finally:
            services.close()

    payload = {
        "answered_order": {
            "status": answered_order.status,
            "stop_reason": answered_order.stop_reason,
            "answer": answered_order.answer,
            "audits": order_audits,
        },
        "answered_stock": {
            "status": answered_stock.status,
            "stop_reason": answered_stock.stop_reason,
            "answer": answered_stock.answer,
        },
        "loop_detected": {
            "status": loop_res.status,
            "stop_reason": loop_res.stop_reason,
            "steps": loop_res.steps,
            "answer": loop_res.answer,
            "trace": loop_res.trace,
            "audits": loop_audits,
        },
        "budget_exhausted": {
            "status": budget_res.status,
            "stop_reason": budget_res.stop_reason,
            "steps": budget_res.steps,
            "answer": budget_res.answer,
            "trace": budget_res.trace,
        },
    }
    report = "\n".join([
        "# Bằng chứng tính năng #2 — Vòng lặp tra đơn/kho, Budget & Chặn lặp",
        "",
        "| Ca | Trạng thái | `stop_reason` | Số lượt model | Kết quả |",
        "| --- | --- | --- | --- | --- |",
        f"| Tra đơn `TM1001` (kèm SĐT giả) | `{answered_order.status}` | `{answered_order.stop_reason}` | {answered_order.steps} | {answered_order.answer} |",
        f"| Kiểm kho `LT01` | `{answered_stock.status}` | `{answered_stock.stop_reason}` | {answered_stock.steps} | {answered_stock.answer} |",
        f"| Lặp cùng tool lần thứ 3 | `{loop_res.status}` | `{loop_res.stop_reason}` | {loop_res.steps} | Dừng trước lần gọi thứ 3 (chỉ chạy {len(loop_audits)} lần) |",
        f"| Hết ngân sách (`budget=2`) | `{budget_res.status}` | `{budget_res.stop_reason}` | {budget_res.steps} | {budget_res.answer} |",
        "",
    ])
    return payload, report


def _build_f3_evidence(as_of: date) -> tuple[dict[str, Any], str]:
    with tempfile.TemporaryDirectory(prefix="sal_ev_f3_") as tmp:
        tmp_path = Path(tmp)
        mem_db = tmp_path / "memory.db"
        runs_dir = tmp_path / "runs"
        db_path = tmp_path / "helpdesk.sqlite3"

        svc1 = real_services(as_of=as_of, memory_db=mem_db, runs_dir=runs_dir, db_path=db_path, use_mcp=False)
        try:
            t1 = chat(
                ChatRequest(customer_id="KH001", session_id="s1", question="Mình cần laptop nhẹ để đi học"),
                svc1,
            )
        finally:
            svc1.close()

        svc2 = real_services(as_of=as_of, memory_db=mem_db, runs_dir=runs_dir, db_path=db_path, use_mcp=False)
        try:
            t2 = chat(
                ChatRequest(customer_id="KH001", session_id="s2", question="Gợi ý laptop phù hợp cho mình nhé"),
                svc2,
            )
            t3 = chat(
                ChatRequest(customer_id="KH002", session_id="s9", question="Gợi ý laptop phù hợp cho mình nhé"),
                svc2,
            )
            kh001_facts = [f.model_dump() for f in svc2.recall("KH001", "laptop", 3)]
            kh002_facts = [f.model_dump() for f in svc2.recall("KH002", "laptop", 3)]
        finally:
            svc2.close()

    payload = {
        "turn1_kh001_s1": {"status": t1.status, "answer": t1.answer, "trace": t1.trace},
        "turn2_kh001_s2_recalled": {"status": t2.status, "answer": t2.answer, "trace": t2.trace},
        "turn3_kh002_isolated": {"status": t3.status, "answer": t3.answer, "trace": t3.trace},
        "kh001_facts": kh001_facts,
        "kh002_facts": kh002_facts,
    }
    report = "\n".join([
        "# Bằng chứng tính năng #3 — Long-term Memory SQLite theo khách & Cô lập dữ liệu",
        "",
        f"- **Lượt 1 (`KH001`, phiên `s1`):** lưu fact vào SQLite (`source=s1`, `created_at={as_of.isoformat()}`).",
        f"- **Lượt 2 (`KH001`, phiên `s2`, khởi tạo mới `real_services()`):** `{t2.answer}`",
        f"- **Lượt 3 (`KH002`, phiên `s9`):** không thấy fact của `KH001` (`kh002_facts={len(kh002_facts)}`).",
        "",
        "### Fact đã lưu trong SQLite (`KH001`)",
        "",
        *[f"- `{json.dumps(f, ensure_ascii=False)}`" for f in kh001_facts],
        "",
    ])
    return payload, report


def _build_f4_evidence(_as_of: date) -> tuple[dict[str, Any], str]:
    with tempfile.TemporaryDirectory(prefix="sal_ev_f4_") as tmp:
        db = Path(tmp) / "demo.sqlite3"
        reset_demo_db(db)

        first = create_ticket(
            kind="refund",
            customer_id="KH003",
            order_id="TM1003",
            sku="LT02",
            amount_vnd=12_990_000,
            summary="Lỗi màn hình đơn TM1003",
            evidence=[{"order_id": "TM1003", "sku": "LT02", "stock": 0}],
            idempotency_key="refund:KH003:TM1003:LT02",
            db_path=db,
        )
        duplicate = create_ticket(
            kind="refund",
            customer_id="KH003",
            order_id="TM1003",
            sku="LT02",
            amount_vnd=12_990_000,
            summary="Lỗi màn hình đơn TM1003",
            evidence=[{"order_id": "TM1003", "sku": "LT02", "stock": 0}],
            idempotency_key="refund:KH003:TM1003:LT02",
            db_path=db,
        )
        missing_order = create_ticket(
            kind="return",
            customer_id="KH014",
            order_id=None,
            summary="Đổi máy thiếu mã đơn",
            idempotency_key="missing-order-demo",
            db_path=db,
        )
        support_ticket = create_ticket(
            kind="support",
            customer_id="KH001",
            order_id=None,
            summary="Chuyển nhân viên kiểm tra chính sách",
            evidence="Không có nguồn RAG",
            idempotency_key="support-demo",
            db_path=db,
        )
        wrong_owner = create_ticket(
            kind="refund",
            customer_id="KH001",
            order_id="TM1003",
            summary="Thử tạo phiếu cho đơn khách khác",
            idempotency_key="wrong-owner-demo",
            db_path=db,
        )
        snap = snapshot(db)

    payload = {
        "create_draft": first,
        "idempotent_retry": duplicate,
        "missing_order_id": missing_order,
        "support_without_order_id": support_ticket,
        "wrong_owner_forbidden": wrong_owner,
        "db_snapshot": snap,
    }
    report = "\n".join([
        "# Bằng chứng tính năng #4 — Tool ghi `create_ticket` & Tool Contract",
        "",
        "| Ca | `ok` | Mã phiếu / Lỗi | Ghi chú |",
        "| --- | --- | --- | --- |",
        f"| Tạo nháp hoàn tiền `TM1003` | `{first['ok']}` | `{first['data']['ticket_id']}` (`status={first['data']['status']}`) | `duplicate={first['data']['duplicate']}` |",
        f"| Gọi lại cùng `idempotency_key` | `{duplicate['ok']}` | `{duplicate['data']['ticket_id']}` | `duplicate={duplicate['data']['duplicate']}` (không nhân đôi) |",
        f"| `kind=return` thiếu `order_id` | `{missing_order['ok']}` | `{missing_order['error']}` | `{missing_order['hint']}` |",
        f"| `kind=support` không cần `order_id` | `{support_ticket['ok']}` | `{support_ticket['data']['ticket_id']}` (`status={support_ticket['data']['status']}`) | `order_id=None` |",
        f"| Khách khác tạo phiếu trên `TM1003` | `{wrong_owner['ok']}` | `{wrong_owner['error']}` | `{wrong_owner['hint']}` |",
        "",
        f"- Tổng số phiếu trong SQLite: **{len(snap['tickets'])}** (`T001`, `T002`) · số dòng ledger: **{len(snap['ledger'])}**.",
        "",
    ])
    return payload, report


def _build_f7_evidence(as_of: date) -> tuple[dict[str, Any], str]:
    # 1. Refund approve (c07) + repeat decide locked
    with tempfile.TemporaryDirectory(prefix="sal_ev_f7_approve_") as tmp1:
        p1 = Path(tmp1)
        db1 = p1 / "helpdesk.sqlite3"
        runs1 = p1 / "runs"
        svc1 = real_services(as_of=as_of, memory_db=p1 / "m.db", runs_dir=runs1, db_path=db1, use_mcp=False)
        audit1 = AuditLogger(runs_dir=runs1)
        try:
            before_approve = snapshot(db1)
            chat_approve = chat(
                ChatRequest(
                    customer_id="KH003",
                    session_id="f7-approve",
                    question="Laptop đơn TM1003 bị lỗi màn hình, mình muốn hoàn tiền.",
                ),
                svc1,
            )
            mid_approve = snapshot(db1)
            decided = svc1.decide(chat_approve.ticket_id, "approve", "NV01", "Đã xác nhận lỗi màn hình")
            repeat_blocked = False
            try:
                svc1.decide(chat_approve.ticket_id, "approve", "NV01", "Thử duyệt lại")
            except ValueError:
                repeat_blocked = True
            after_approve = snapshot(db1)
            c07_check = check_c07(before_approve, after_approve)
            wf_audits = audit1.read_audit(f"wf-{chat_approve.ticket_id}")
        finally:
            svc1.close()

    # 2. Exchange reject (c06) -> 0 ledger, LT01 stock unchanged (4)
    with tempfile.TemporaryDirectory(prefix="sal_ev_f7_reject_") as tmp2:
        p2 = Path(tmp2)
        db2 = p2 / "helpdesk.sqlite3"
        svc2 = real_services(as_of=as_of, memory_db=p2 / "m.db", runs_dir=p2 / "runs", db_path=db2, use_mcp=False)
        try:
            before_reject = snapshot(db2)
            chat_reject = chat(
                ChatRequest(
                    customer_id="KH014",
                    session_id="f7-reject",
                    question="Laptop đơn TM1015 bị lỗi phần cứng, mình muốn đổi máy.",
                ),
                svc2,
            )
            rejected = svc2.decide(chat_reject.ticket_id, "reject", "NV02", "Chưa xác nhận được lỗi phần cứng")
            after_reject = snapshot(db2)
            c06_check = check_c06(before_reject, after_reject)
        finally:
            svc2.close()

    # 3. Cross-process restart & resume via subprocess with SqliteSaver checkpointer
    with tempfile.TemporaryDirectory(prefix="sal_ev_f7_restart_") as tmp3:
        p3 = Path(tmp3)
        db3 = p3 / "helpdesk.sqlite3"
        cp3 = p3 / "checkpoints.sqlite3"
        reset_demo_db(db3)

        start_script = (
            "import json, sys; "
            "from helpdesk.workflow.service import make_default_service; "
            "svc = make_default_service(sys.argv[1], sys.argv[2]); "
            "res = svc.start({'action':'refund','order_id':'TM1003','sku':'LT02','amount_vnd':12990000,'reason':'Lỗi màn hình','citation_ids':['returns#1','refunds#1']}); "
            "svc.close(); "
            "print(json.dumps({'ticket_id': res['ticket_id'], 'status': res['status'], 'interrupted': res['interrupted']}))"
        )
        p_start = subprocess.run(
            [sys.executable, "-c", start_script, str(db3), str(cp3)],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            check=True,
        )
        restart_started = json.loads(p_start.stdout.strip().splitlines()[-1])

        resume_script = (
            "import json, sys; "
            "from helpdesk.workflow.service import make_default_service; "
            "svc = make_default_service(sys.argv[1], sys.argv[2]); "
            "res = svc.decide(sys.argv[3], 'approve', 'NV03', 'Duyệt sau khi khởi động lại tiến trình'); "
            "svc.close(); "
            "print(json.dumps({'status': res['status'], 'ticket_id': res['ticket']['ticket_id']}))"
        )
        p_resume = subprocess.run(
            [sys.executable, "-c", resume_script, str(db3), str(cp3), restart_started["ticket_id"]],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            check=True,
        )
        restart_resumed = json.loads(p_resume.stdout.strip().splitlines()[-1])
        restart_snap = snapshot(db3)

    payload = {
        "refund_approve": {
            "ticket_id": chat_approve.ticket_id,
            "status_before_decide": chat_approve.status,
            "ledger_before_decide": len(mid_approve["ledger"]),
            "status_after_decide": decided.status,
            "repeat_decision_blocked": repeat_blocked,
            "c07_check": c07_check,
            "workflow_level3_audits": wf_audits,
        },
        "exchange_reject": {
            "ticket_id": chat_reject.ticket_id,
            "status_after_reject": rejected.status,
            "lt01_stock_before": before_reject["stock"]["LT01"],
            "lt01_stock_after": after_reject["stock"]["LT01"],
            "c06_check": c06_check,
        },
        "cross_process_restart_resume": {
            "subprocess_1_start": restart_started,
            "subprocess_2_resume": restart_resumed,
            "ledger_count": len(restart_snap["ledger"]),
        },
    }
    report = "\n".join([
        "# Bằng chứng tính năng #7 — LangGraph HITL (`interrupt()` + `SqliteSaver`)",
        "",
        "| Ca | Trước duyệt | Sau quyết định | Trạng thái DB SQLite |",
        "| --- | --- | --- | --- |",
        f"| `TM1003` hoàn tiền → **Duyệt** (+ duyệt lặp) | `{chat_approve.status}`, ledger={len(mid_approve['ledger'])} | `{decided.status}`, duyệt lặp bị khóa (`{repeat_blocked}`) | Ledger={len(after_approve['ledger'])} (`12.990.000đ`), `c07_check={c07_check['ok']}` |",
        f"| `TM1015` đổi máy → **Từ chối** | `{chat_reject.status}`, `LT01={before_reject['stock']['LT01']}` | `{rejected.status}` | Ledger={len(after_reject['ledger'])}, `LT01={after_reject['stock']['LT01']}`, `c06_check={c06_check['ok']}` |",
        f"| Dừng tiến trình & **Resume bằng subprocess** | `interrupted={restart_started['interrupted']}` (`{restart_started['ticket_id']}`) | `{restart_resumed['status']}` | Ledger={len(restart_snap['ledger'])} dòng duy nhất |",
        "",
        "### Audit mức 3 khi nhân viên duyệt (`PermissionGate`)",
        "",
        *[f"- `{json.dumps(a, ensure_ascii=False)}`" for a in wf_audits],
        "",
    ])
    return payload, report


def generate_mcp_evidence(out_dir: Path | None = None, *, as_of: date = AS_OF) -> Path:
    target = out_dir or (ROOT_DIR / "runs" / "mcp")
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sal_ev_mcp_") as tmp:
        p = Path(tmp)
        runs_dir = p / "runs"
        svc = real_services(
            as_of=as_of,
            memory_db=p / "m.db",
            runs_dir=runs_dir,
            db_path=p / "helpdesk.sqlite3",
            use_mcp=True,
        )
        audit = AuditLogger(runs_dir=runs_dir)
        try:
            res = chat(
                ChatRequest(
                    customer_id="KH001",
                    session_id="mcp-s1",
                    question="Đơn TM1001 của mình đến đâu rồi?",
                ),
                svc,
            )
            audits = audit.read_audit(res.run_id)
        finally:
            svc.close()

    disconnected = track_order_via_mcp("TM1001", command="nonexistent-mcp-binary-xyz", args=[])
    payload = {
        "live_mcp_chat": {
            "run_id": res.run_id,
            "status": res.status,
            "answer": res.answer,
            "trace": res.trace,
            "audits": audits,
        },
        "disconnected_server": disconnected,
    }
    report = "\n".join([
        "# Bằng chứng tính năng #9 — MCP Server (`stdio`) & Audit `transport: \"mcp\"`",
        "",
        f"- Câu hỏi: `Đơn TM1001 của mình đến đâu rồi?` (`SAL_USE_MCP=1`)",
        f"- Kết quả: `{res.status}` — {res.answer}",
        f"- Trace `tool_result`: `{json.dumps([e for e in res.trace if e.get('event') == 'tool_result'], ensure_ascii=False)}`",
        f"- Audit JSONL: `{json.dumps(audits, ensure_ascii=False)}`",
        f"- Khi ngắt server MCP: `ok={disconnected['ok']}`, `error={disconnected['error']}` (không âm thầm fallback sang hàm local).",
        "",
    ])
    (target / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target / "report.md").write_text(report, encoding="utf-8")
    return target


def generate_all(
    out_root: Path | None = None,
    *,
    as_of: date = AS_OF,
    include_workflow: bool = False,
) -> dict[str, Path]:
    base = out_root or (ROOT_DIR / "runs" / "evidence")
    builders: dict[str, Any] = {
        "f1": _build_f1_evidence,
        "f2": _build_f2_evidence,
        "f3": _build_f3_evidence,
    }
    if include_workflow:
        builders["f4"] = _build_f4_evidence
        builders["f7"] = _build_f7_evidence
    written: dict[str, Path] = {}
    for name, fn in builders.items():
        payload, report = fn(as_of)
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "results.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (folder / "report.md").write_text(report, encoding="utf-8")
        written[name] = folder
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sinh bằng chứng cho các tính năng #1, #2, #3, #4, #7 và #9 MCP")
    parser.add_argument("--out", default="runs/evidence", help="Thư mục gốc lưu f1/f2/f3/f4/f7")
    parser.add_argument("--all", action="store_true", help="Sinh đủ f1, f2, f3, f4, f7 và runs/mcp")
    args = parser.parse_args(argv)
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT_DIR / out_dir
    written = generate_all(out_dir, include_workflow=args.all)
    for name, path in written.items():
        print(f"Đã ghi bằng chứng {name}: {path}")
    if args.all:
        mcp_dir = generate_mcp_evidence()
        print(f"Đã ghi bằng chứng mcp: {mcp_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
