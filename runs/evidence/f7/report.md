# Bằng chứng tính năng #7 — LangGraph HITL (`interrupt()` + `SqliteSaver`)

| Ca | Trước duyệt | Sau quyết định | Trạng thái DB SQLite |
| --- | --- | --- | --- |
| `TM1003` hoàn tiền → **Duyệt** (+ duyệt lặp) | `pending_approval`, ledger=0 | `approved`, duyệt lặp bị khóa (`True`) | Ledger=1 (`12.990.000đ`), `c07_check=True` |
| `TM1015` đổi máy → **Từ chối** | `pending_approval`, `LT01=4` | `rejected` | Ledger=0, `LT01=4`, `c06_check=True` |
| Dừng tiến trình & **Resume bằng subprocess** | `interrupted=True` (`T001`) | `approved` | Ledger=1 dòng duy nhất |

### Audit mức 3 khi nhân viên duyệt (`PermissionGate`)

- `{"run_id": "wf-T001", "ts": "2026-12-19T15:47:58.133+00:00", "call_id": "call-866f8e2e", "tool": "commit_refund", "args": {"ticket_id": "T001", "order_id": "TM1003", "sku": "LT02", "amount_vnd": 12990000}, "ok": true, "result_summary": "{\"authorized\": true, \"ticket_id\": \"T001\", \"approved_by\": \"NV01\"}", "decision": "approved_and_executed", "approved_by": "NV01", "reason": null, "level": 3, "transport": "local", "role": "workflow", "customer_id": "KH003", "session_id": "staff-workflow", "intent": null, "ticket_id": "T001", "error": null}`
