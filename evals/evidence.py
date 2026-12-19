"""Generate deterministic, secret-free evidence bundles for features #1, #2, and #3.

- runs/evidence/f1/: intent classifier -> Pydantic JSON, retry <= 2, schema_error
- runs/evidence/f2/: lookup loop -> answered, budget_exhausted, loop_detected
- runs/evidence/f3/: SQLite long-term memory across sessions + customer isolation (real_services)
"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import tempfile
from typing import Any

from helpdesk.agent import chat
from helpdesk.config import AS_OF, ROOT_DIR
from helpdesk.contracts import ChatRequest
from helpdesk.model import ModelReply, ToolCall
from helpdesk.runtime.audit import AuditLogger
from helpdesk.runtime.services import real_services


def _build_f1_evidence(as_of: date) -> tuple[dict[str, Any], str]:
    with tempfile.TemporaryDirectory(prefix="sal_ev_f1_") as tmp:
        tmp_path = Path(tmp)
        services = real_services(as_of=as_of, memory_db=tmp_path / "memory.db", runs_dir=tmp_path / "runs")

        valid_res = chat(
            ChatRequest(customer_id="KH001", session_id="f1-ok", question="Đơn TM1001 của mình đến đâu rồi?"),
            services,
        )

        # Retry once on malformed JSON, then succeed on attempt 2.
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

        # Fail 3 consecutive schema attempts (1 initial + 2 retries) -> schema_error.
        bad_res = chat(
            ChatRequest(customer_id="KH001", session_id="f1-err", question="Hỏi bất kỳ"),
            services,
            chat_fn=lambda _m, _t: ModelReply("{bad-json"),
        )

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
        services = real_services(as_of=as_of, memory_db=tmp_path / "memory.db", runs_dir=runs_dir)
        audit = AuditLogger(runs_dir=runs_dir)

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

        svc1 = real_services(as_of=as_of, memory_db=mem_db, runs_dir=runs_dir)
        t1 = chat(
            ChatRequest(customer_id="KH001", session_id="s1", question="Mình cần laptop nhẹ để đi học"),
            svc1,
        )

        # New services instance pointed at the same SQLite DB simulates returning later.
        svc2 = real_services(as_of=as_of, memory_db=mem_db, runs_dir=runs_dir)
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


def generate_all(out_root: Path | None = None, *, as_of: date = AS_OF) -> dict[str, Path]:
    base = out_root or (ROOT_DIR / "runs" / "evidence")
    builders = {
        "f1": _build_f1_evidence,
        "f2": _build_f2_evidence,
        "f3": _build_f3_evidence,
    }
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
    parser = argparse.ArgumentParser(description="Sinh bằng chứng cho các tính năng #1, #2, #3 (A + D)")
    parser.add_argument("--out", default="runs/evidence", help="Thư mục gốc lưu f1/f2/f3")
    args = parser.parse_args(argv)
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT_DIR / out_dir
    written = generate_all(out_dir)
    for name, path in written.items():
        print(f"Đã ghi bằng chứng {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
